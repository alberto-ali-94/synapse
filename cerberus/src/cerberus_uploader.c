#include <stdio.h>
#include <time.h>
#include <curl/curl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <errno.h>
#include <unistd.h>
#include <stdbool.h>
#include <poll.h>
#include <signal.h>
//#include <sqlite3.h>

#include "core/cerberus_config.h"
#include "storage/archive_manager.h"
#include "storage/event_store.h"
#include "storage/event_delivery.h"
#include "core/shutdown_signals.h"
#include "core/uploader_notification.h"
#include "network/upload_client.h"


#define MAX_POLL_TIMEOUT_MS 300000

/** @brief Initializes libcurl, loads the Cerberus configuration and prepares the local event database for the uploader.
 * Inizializza libcurl, carica la configurazione di Cerberus e prepara il database locale degli eventi per il processo di invio. */
int main(void){
    
    struct sockaddr_un addr = {
    .sun_family = AF_UNIX,
    .sun_path = UPLOADER_SOCKET_PATH
    };
    
    bool socket_bound = false;
    CerberusConfig config;
    CURLcode CURL_res;
    sqlite3 *db = NULL;
    struct pollfd fds[2];
    int rc;
    int socket_fd = -1;
    int signal_fd = -1;
    int exit_code = 0;
    
    // Init (folder, SQLite3 DB, SQLite tables)
    CURL_res = curl_global_init(CURL_GLOBAL_DEFAULT);
    if(CURL_res != CURLE_OK){
        fprintf(stderr, "Errore curl_global_init(): %s\n", curl_easy_strerror(CURL_res));
        return 1;
    }
    if (load_cerberus_config(CERBERUS_CONFIG_PATH, &config) != 0
            || ensure_directory("data") != 0
            || event_store_open("data/cerberus.db", &db) != 0
            || event_store_init(db) != 0){
        exit_code = 1;
        goto cleanup;
    }

    // Signal handling
    signal_fd = open_shutdown_signal_fd();
    if (signal_fd == -1){
        fprintf(stderr,"Error creating signal_fd\n");
        exit_code = 1;
        goto cleanup;
    }

    // Unix Domain Socket init
    socket_fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (socket_fd == -1){
        perror("Socket");
        exit_code = 1;
        goto cleanup;
    }
    
    // Unix Domain Socket binding
    rc = bind(socket_fd, (struct sockaddr *)&addr,sizeof(addr));
    if (rc == -1){
        perror("Bind");
        exit_code = 1;
        goto cleanup;
    }
    socket_bound = true;

    // Poll struct init
    fds[0].fd = socket_fd;
    fds[0].events = POLLIN;
    fds[1].fd = signal_fd;
    fds[1].events = POLLIN;


    int timeout_ms;

    while (1){

        // Recupero consegne interrotte
        time_t now = time(NULL);
        if (now <= 0){
            fprintf(stderr, "Unexpected error in time() funciton: non-positive value retrieved\n");
            exit_code = 1;
            goto cleanup;
        }

        rc = event_delivery_recover(db, now);
        if (rc == -1){
            fprintf(stderr, "Technical error while recovering interrupted deliveries in DB\n");
                exit_code = 1;
                goto cleanup;
        }

        // Recupero e invio eventi disponibili
        StoredEvent event = {0};
        sqlite3_int64 attempt = 0;
        rc = event_delivery_claim(db, (sqlite3_int64)now, &event, &attempt);
        if (rc == -1){
            exit_code = 1;
            goto cleanup;
        }
        if (rc == 0){
            long http_status = 0;
            int upload_result;
            upload_result = send_event(config.upload_url, event.event_id, event.metadata_json, event.clip_path, &http_status);
            // DELIVERED
            if (upload_result == 0 && http_status >= 200 && http_status < 300){
                rc = event_delivery_delivered(db, event.event_id, attempt, (sqlite3_int64)time(NULL), http_status);
            }
            // RETRY
            else if(upload_result != 0 ||
                    http_status == 408 || 
                    http_status == 429 ||
                    (http_status >=500 && http_status < 600)){
                const char *error = upload_result != 0 ? "HTTPS transfer failed" : "Temporary HTTP server error";
                rc = event_delivery_retry(db, event.event_id, attempt, (sqlite3_int64)time(NULL), http_status, error);
            }
            // ERROR
            else {
                const char *error = "Permanent HTTP server error";
                rc = event_delivery_failed(db, event.event_id, attempt, (sqlite3_int64)time(NULL), http_status, error); 
            }
            if(rc == -1){
                    fprintf(stderr, "Technical error while writing the event in DB\n");
                    exit_code = 1;
                    event_store_free(&event);
                    goto cleanup;
                }
                if(rc == 1){
                    printf("[SQLite] Transaction refused\n");
                }

            // Potrebbero esserci altri eventi da inviare. Con timeout = 0 Poll() gestisce i FD e termina subito se non ha ricevuto nulla
            // Così il programma rimane in ascolto dei segnali
            timeout_ms = 0;
        } else { 
            sqlite3_int64 due_at;
            rc = event_delivery_next_due(db, &due_at);
            if (rc == -1) {
                exit_code = 1;
                goto cleanup;
            }
            else if (rc == 1) {
                timeout_ms = MAX_POLL_TIMEOUT_MS;
            }
            else if (due_at <= now) {
                timeout_ms = 0;
            }
            else if ((due_at - now) > (MAX_POLL_TIMEOUT_MS / 1000)) {
                timeout_ms = MAX_POLL_TIMEOUT_MS;
            }
            else {
                timeout_ms = (int)((due_at - now) * 1000);
            }
        }
        event_store_free(&event);


        rc = poll(fds,2,timeout_ms);
        /* ----- Poll Error Handling -----*/
        if (rc == -1 && errno == EINTR){
            continue;
        }
        if(rc < 0){
            perror("Waiting for monitored events with poll failed");
            exit_code = 1;
            goto cleanup;
        }
        

        /* ----- Handle a shutdown signal - Gestisci un segnale di arresto -----*/
        if(fds[1].revents & POLLERR){
            fprintf(stderr, "Signal fd reported POLLERR\n");
            exit_code = 1;
            goto cleanup;
        }else if(fds[1].revents & POLLNVAL){
            fprintf(stderr, "Signal descriptor reported POLLNVAL\n");
            exit_code = 1;
            goto cleanup;
        }else if(fds[1].revents & POLLIN){
            ShutdownSignal signal;
            if (read_shutdown_signal(signal_fd, &signal) == -1) {
                perror("Error receiving signal");
                exit_code = 1;
                goto cleanup;
            }

            if (signal.number == SIGINT || signal.number == SIGTERM) {
                printf("Received [%u]\n", signal.number);
                printf("\t--> sent from PID [%u]\n", signal.sender_pid);
                goto cleanup;
            }
        }else if(fds[1].revents & POLLHUP){
            fprintf(stderr, "Signal FD reported POLLHUP\n");
            exit_code = 1;
            goto cleanup;
        }
        
        
        // Ricezione notifiche da Cerberus. E' necessario il consumo del messaggio con recv() altrimenti poll riceverebbe continuamente POLLIN per via della coda piena
        if(fds[0].revents & POLLERR){
            fprintf(stderr, "Cerberus Unix Domain Socket descriptor reported POLLERR\n");
            exit_code = 1;
            goto cleanup;
        }else if(fds[0].revents & POLLNVAL){
            fprintf(stderr, "Cerberus Unix Domain Socket descriptor reported POLLNVAL\n");
            exit_code = 1;
            goto cleanup;
        }else if(fds[0].revents & POLLIN){
            char notification;
            ssize_t n;
            n = recv(socket_fd, &notification, sizeof(notification), 0);
            if (n == -1){
                if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR){
                    continue;
                }
                perror("Recv()");
                exit_code = 1;
                goto cleanup;
            }

        }else if(fds[0].revents & POLLHUP){
            fprintf(stderr, "Cerberus Unix Domain Socket descriptor reported POLLHUP\n");
            exit_code = 1;
            goto cleanup;
        }

    }








    // -------------------------- CLOSURE & CLEAN UP --------------------------
    cleanup:
    if (db != NULL){
        if(event_store_close(&db) == -1){
            exit_code = 1;
        } 
    }
    curl_global_cleanup();
    if (socket_fd != -1){
        close(socket_fd);
    }
    if (socket_bound){
        if (unlink(addr.sun_path)){
            perror("Unlink");
            exit_code = 1;
        }
    }
    if (signal_fd != -1){
        close(signal_fd);
    }
    return exit_code;

}
