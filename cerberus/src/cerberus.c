/* 01. POSIX features and headers
 * 01. Funzioni POSIX e intestazioni */
#define _GNU_SOURCE

#include <stdio.h>
#include <poll.h>
#include <unistd.h>
#include <errno.h>
#include <string.h>
#include <stdlib.h>
#include <fcntl.h>
#include <limits.h>
#include "video/segment_buffer.h"
#include "video/ffmpeg_video.h"
#include "core/child_process.h"
#include "core/shutdown_signals.h"
#include "core/uploader_notification.h"
#include "storage/archive_manager.h"
#include "storage/event_store.h"
#include "storage/recognition_recovery.h"
#include "core/cerberus_config.h"
#include "core/io.h"
#include "metadata/metadata_validator.h"
#include <stddef.h>
#include <sys/inotify.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <signal.h>

/* 02. Segment and archive configuration
 * 02. Configurazione dei segmenti e dell’archivio */
#define __SEGMENT_DIRECTORY "/dev/shm/cerberus"
static char recognition_frames[] = "7";
static const char default_archive_root[] = "events";
static const char clip_name[] = "clip.mp4";


/** @brief Runs motion-triggered RTSP capture and archives clips until shutdown.
 * Gestisce l’acquisizione RTSP su movimento e archivia le clip fino allo spegnimento. */
int main(int argc, char *argv[]){
    /* 03. Process and I/O state
     * 03. Stato dei processi e delle risorse */
    pid_t onvif_pid;
    pid_t ffmpeg_pid;
    pid_t ffmpeg_concat;
    int onvif_started = 0;
    int ffmpeg_started = 0;
    int concat_started = 0;
    static RecognitionOutput output;
    pid_t recognition_pid = 0;
    RecognitionJob *recognition_first = NULL;
    RecognitionJob *recognition_last = NULL;
    char clip_started_at[sizeof recognition_first->started_at];
    int pipe_fd[2] = {-1, -1};
    int recognition_pipe_fd[2] = {-1, -1};
    int fd_notify = -1;
    int signal_fd = -1;
    int uploader_fd = -1;
    FILE *fp_csv = NULL;
    SegmentBuffer buffer = {0};
    bool motion = false;
    int event_target = 0;
    char session_path[] = __SEGMENT_DIRECTORY "/session-XXXXXX";
    char segment_index_path[sizeof session_path + sizeof "/segments.csv"];
    char segment_file_pattern[sizeof session_path + sizeof "/segment-%03d.ts"];
    char segment_file_concat[sizeof session_path + sizeof "/event.ffconcat"];
    int spool_fd = -1;
    bool session_created = false;

    if (argc > 2) {
        fprintf(stderr, "Uso: %s [radice_archivio]\n", argv[0]);
        return 1;
    }

    CerberusConfig config;
    if (load_cerberus_config(CERBERUS_CONFIG_PATH, &config) == -1) {
        return 1;
    }

    int rc;
    const char *archive_root = (argc == 2) ? argv[1] : default_archive_root;
    sqlite3 *db = NULL;
    char absolute_root[PATH_MAX];
    char event_path[PATH_MAX];
    char clip_path[sizeof event_path + sizeof clip_name];
    bool event_dir_pending = false;
    char *staging_path = NULL;
    int exit_code = 0;

    print_cerberus_logo();

    /* 04. Set up shutdown signals
     * 04. Prepara i segnali di arresto */
    signal_fd = open_shutdown_signal_fd();
    if (signal_fd == -1) {
        perror("Cannot set up shutdown signals");
        exit_code = 1;
        goto cleanup;
    }

    uploader_fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (uploader_fd == -1) {
        perror("Uploader notifications disabled");
    }

    /* 05. Prepare the event archive and start the FFmpeg segmenter
     * 05. Prepara l'archivio evento e avvia il segmentatore FFmpeg */
    if (mkdir_archive_root(archive_root, strlen(archive_root)) == -1) {
        perror(archive_root);
        exit_code = 1;
        goto cleanup;
    }
    if (!realpath(archive_root, absolute_root)) {
        perror(archive_root);
        exit_code = 1;
        goto cleanup;
    }
    archive_root = absolute_root;
    if (ensure_directory("data") < 0 || ensure_directory(RECOGNITION_DIR) < 0 ||
        event_store_open("data/cerberus.db", &db) < 0 || event_store_init(db) < 0 ||
        recognition_recover(db, config.device_id, config.camera_id,
                            &recognition_first, &recognition_last) < 0) {
        fprintf(stderr, "Cannot initialize local event storage or recover pending clips\n");
        exit_code = 1;
        goto cleanup;
    }
    if (mkdir_camera_event(archive_root, config.camera_id, event_path, sizeof event_path) == -1) {
        perror("Impossibile creare la cartella evento");
        exit_code = 1;
        goto cleanup;
    }
    event_dir_pending = true;
    snprintf(clip_path, sizeof clip_path, "%s/%s", event_path, clip_name);
    printf("Cartella evento: %s\n", event_path);
    fflush(stdout);

    if (ensure_directory(__SEGMENT_DIRECTORY) == -1) {
        exit_code = 1;
        goto cleanup;
    }

    if (mkdtemp(session_path) == NULL) {
        perror("Cannot create segment session");
        exit_code = 1;
        goto cleanup;
    }
    session_created = true;
    spool_fd = open(session_path, O_DIRECTORY | O_RDONLY | O_CLOEXEC);
    if (spool_fd == -1) {
        perror(session_path);
        exit_code = 1;
        goto cleanup;
    }
    snprintf(segment_index_path, sizeof segment_index_path, "%s/segments.csv", session_path);
    snprintf(segment_file_pattern, sizeof segment_file_pattern, "%s/segment-%%03d.ts", session_path);
    snprintf(segment_file_concat, sizeof segment_file_concat, "%s/event.ffconcat", session_path);

    rc = start_rtsp_segmenter(&ffmpeg_pid, config.rtsp_url, segment_index_path, segment_file_pattern);
    if (rc != 0){
        exit_code = 1;
        goto cleanup;
    }
    ffmpeg_started = 1;

    /* 06. Connect the ONVIF listener
     * 06. Collega il listener ONVIF */
    if (pipe(pipe_fd) == -1){
        perror("Cannot create Python stdout pipe");
        exit_code = 1;
        goto cleanup;
    }

    char *python_path = ".venv/bin/python";
    char *python_motion_args[] = {
        python_path,
        "src/python/onvif_motion.py", "--continuous", config.onvif_host, config.onvif_port,
        config.onvif_username, config.onvif_password,
        NULL
    };
    rc = run_child_pd(&onvif_pid, python_path, python_motion_args, 1, pipe_fd);
    if (rc != 0){
        exit_code = 1;
        goto cleanup;
    }
    onvif_started = 1;

    // Close the parent’s write end so the reader can see EOF.
    // Chiude la scrittura nel padre per poter rilevare l’EOF.
    rc = close(pipe_fd[1]);
    pipe_fd[1] = -1;
    if (rc == -1){
        perror("Cannot close the parent's pipe write end");
        exit_code = 1;
        goto cleanup;
    }

    /* 07. Wait for the segment index
     * 07. Attendi l’indice dei segmenti */
    fp_csv = wait_open_file(segment_index_path, signal_fd);
    if (fp_csv == NULL) {
        if (errno == ECANCELED) {
            goto cleanup;
        }
        if (errno == ETIMEDOUT) {
            fprintf(stderr, "Timed out waiting for %s\n", segment_index_path);
        } else {
            perror(segment_index_path);
        }
        exit_code = 1;
        goto cleanup;
    }

    /* 08. Watch the index and set up poll
     * 08. Monitora l’indice e prepara poll */
    fd_notify = inotify_init1(IN_CLOEXEC);
    if (fd_notify == -1 || inotify_add_watch(fd_notify, segment_index_path, IN_MODIFY) == -1) {
        perror("inotify");
        exit_code = 1;
        goto cleanup;
    }

    struct pollfd fds[4];
    fds[3].events = POLLIN;
    fds[0].fd = fd_notify;
    fds[0].events = POLLIN;

    fds[1].fd = pipe_fd[0];
    fds[1].events = POLLIN;

    fds[2].fd = signal_fd;
    fds[2].events = POLLIN;

    /* 09. Run the event loop
     * 09. Esegui il ciclo degli eventi */
    bool read_initial_csv = true;
    while (1){
        /* Keep the queue head until stdout reaches EOF and the child is reaped. */
        if (recognition_pid > 0 && recognition_pipe_fd[0] == -1) {
            int status;
            pid_t finished = waitpid(recognition_pid, &status, WNOHANG);
            if (finished == recognition_pid) {
                if (!WIFEXITED(status) || WEXITSTATUS(status) != 0 ||
                    output.overflow || output.used == 0) {
                    fprintf(stderr, "Face recognition failed for %s\n", recognition_first->clip_path);
                } else if (memchr(output.json, '\0', output.used) != NULL) {
                    fprintf(stderr, "Embedded NUL in recognition output for %s\n",
                            recognition_first->clip_path);
                } else if (!validate_metadata(output.json, config.device_id, config.camera_id,
                                              recognition_first->started_at)) {
                    fprintf(stderr, "Invalid recognition metadata for %s\n",
                            recognition_first->clip_path);
                } else {
                    if (recognition_commit(db, recognition_first, output.json) < 0) {
                        fprintf(stderr, "Event not committed. Recovery ticket retained for %s\n",
                                recognition_first->clip_path);
                    } else if (uploader_fd != -1 && notify_uploader(uploader_fd) < 0) {
                        perror("Cannot notify uploader");
                    }
                    if (fwrite(output.json, 1, output.used, stdout) != output.used ||
                        fflush(stdout) == EOF) {
                        perror("Cannot forward recognition output");
                    }
                }
                recognition_pid = 0;
                remove_recognition_job(&recognition_first, &recognition_last);
            } else if (finished == -1 && errno != EINTR) {
                int wait_error = errno;
                perror("Cannot wait for face recognition");
                if (wait_error == ECHILD) {
                    recognition_pid = 0;
                    remove_recognition_job(&recognition_first, &recognition_last);
                } else {
                    exit_code = 1;
                    goto cleanup;
                }
            }
        }

        if (concat_started) {
            int status;
            pid_t finished = waitpid(ffmpeg_concat, &status, WNOHANG);
            if (finished == ffmpeg_concat) {
                concat_started = 0;
                if (WIFEXITED(status) && WEXITSTATUS(status) == 0) {
                    struct stat destination;
                    if (stat(staging_path, &destination) == -1 || destination.st_size == 0) {
                        fprintf(stderr, "FFmpeg produced no MP4 data\n");
                        exit_code = 1;
                    } else if (recognition_track(clip_path, config.device_id, config.camera_id,
                                                 clip_started_at) < 0) {
                        /* Never unlink completed footage if the recovery journal is unavailable. */
                        fprintf(stderr, "Cannot track clip. Completed file retained at %s\n", staging_path);
                        free(staging_path);
                        staging_path = NULL;
                        event_dir_pending = false;
                        exit_code = 1;
                    } else if (renameat2(AT_FDCWD, staging_path, AT_FDCWD, clip_path, RENAME_NOREPLACE) == -1) {
                        perror(clip_path);
                        fprintf(stderr, "Unpublished clip retained at %s\n", staging_path);
                        free(staging_path);
                        staging_path = NULL;
                        event_dir_pending = false;
                        exit_code = 1;
                    } else {
                        free(staging_path);
                        staging_path = NULL;
                        event_dir_pending = false;
                        printf("Clip salvata in %s\n", clip_path);
                        fflush(stdout);

                        /* Queue only published clips and keep capture running during recognition.
                         * Accoda solo le clip salvate e continua a ricevere il flusso durante l’analisi. */
                        if (clip_started_at[0] == '\0') {
                            fprintf(stderr, "Skipping recognition for %s: missing start time\n", clip_path);
                        } else if (queue_recognition_job(&recognition_first, &recognition_last,
                                                         clip_path, clip_started_at) == -1) {
                            fprintf(stderr, "Cannot queue face recognition for %s\n", clip_path);
                        }
                    }
                } else {
                    if (WIFEXITED(status)) {
                        fprintf(stderr, "FFmpeg concat exited with code %d\n", WEXITSTATUS(status));
                    } else if (WIFSIGNALED(status)) {
                        fprintf(stderr, "FFmpeg concat stopped by signal %d\n", WTERMSIG(status));
                    }
                    exit_code = 1;
                }
                if (exit_code != 0) {
                    goto cleanup;
                }

                unpin_segments(&buffer);
                while (buffer.count > SEGMENT_OLD_PIN) {
                    if (discard_oldest_segment(spool_fd, &buffer) == -1) {
                        perror("Cannot discard the oldest segment");
                        exit_code = 1;
                        goto cleanup;
                    }
                }
                motion = false;
                fds[0].fd = fd_notify;
                read_initial_csv = true;
            }
            if (finished == -1 && errno != EINTR) {
                perror("Cannot wait for FFmpeg concat");
                if (errno == ECHILD) {
                    concat_started = 0;
                }
                exit_code = 1;
                goto cleanup;
            }
        }

        fds[3].fd = recognition_pipe_fd[0];
        bool awaiting_exit = recognition_pid > 0 && fds[3].fd == -1;
        int timeout_ms = read_initial_csv || (recognition_pid == 0 && recognition_first != NULL)
            ? 0 : ((concat_started || awaiting_exit) ? 100 : 15000);
        rc = poll(fds, 4, timeout_ms);
        if (rc == -1 && errno == EINTR){
            continue;
        }
        if(rc < 0){
            perror("Waiting for monitored events with poll failed");
            exit_code = 1;
            goto cleanup;
        }
        if (rc == 0 && timeout_ms == 15000) {
            fprintf(stderr, "No new video segments for 15 seconds\n");
            exit_code = 1;
            goto cleanup;
        }

        /* ----- Handle a shutdown signal - Gestisci un segnale di arresto -----*/
        if(fds[2].revents & POLLERR){
            fprintf(stderr, "Signal fd reported POLLERR\n");
            exit_code = 63;
            goto cleanup;
        }else if(fds[2].revents & POLLNVAL){
            fprintf(stderr, "Signal descriptor reported POLLNVAL\n");
            exit_code = 64;
            goto cleanup;
        }else if(fds[2].revents & POLLIN){
            ShutdownSignal signal;
            if (read_shutdown_signal(signal_fd, &signal) == -1) {
                perror("Error receiving signal");
                exit_code = 69;
                goto cleanup;
            }
            printf("Received [%u]\n", signal.number);
            printf(" --> sent from PID [%u]\n", signal.sender_pid);

            if (signal.number == SIGINT || signal.number == SIGTERM) {
                goto cleanup;
            }
        }else if(fds[2].revents & POLLHUP){
            fprintf(stderr, "Signal FD reported POLLHUP\n");
            exit_code = 67;
            goto cleanup;
        }

        if (fds[3].revents & (POLLERR | POLLNVAL)) {
            fprintf(stderr, "Recognition pipe polling failed\n");
            exit_code = 1;
            goto cleanup;
        }
        if ((fds[3].revents & (POLLIN | POLLHUP)) &&
            read_recognition(&recognition_pipe_fd[0], &output) == -1) {
            exit_code = 1;
            goto cleanup;
        }

        /* Give each saved clip its own Python run, with one active analysis at a time.
         * Avvia Python per ogni clip salvata, con una sola analisi attiva alla volta. */
        while (recognition_pid == 0 && recognition_first != NULL) {
            if (pipe2(recognition_pipe_fd, O_CLOEXEC) == -1) {
                perror("Cannot create Python recognition stdout pipe");
                exit_code = 1;
                goto cleanup;
            }
            int recognition_flags = fcntl(recognition_pipe_fd[0], F_GETFL);
            if (recognition_flags == -1) {
                perror("Cannot retrieve flags for recognition pipe");
                exit_code = 1;
                goto cleanup;
            }
            if (fcntl(recognition_pipe_fd[0], F_SETFL, recognition_flags | O_NONBLOCK) == -1) {
                perror("Error setting flags for recognition pipe");
                exit_code = 1;
                goto cleanup;
            }

            char *recognition_args[] = {
                python_path, "src/python/face_recognition_video.py",
                "--frames", recognition_frames,
                "--device-id", config.device_id,
                "--camera-id", config.camera_id,
                "--started-at", recognition_first->started_at,
                "--", recognition_first->clip_path,
                NULL
            };
            pid_t pid;
            if (run_child_pd(&pid, python_path, recognition_args, 1, recognition_pipe_fd) == 0) {
                output.used = 0;
                output.overflow = false;
                recognition_pid = pid;
            } else {
                fprintf(stderr, "Cannot start face recognition for %s\n", recognition_first->clip_path);
                remove_recognition_job(&recognition_first, &recognition_last);
            }
            if (close_recognition_fd(&recognition_pipe_fd[1]) == -1) {
                exit_code = 1;
                goto cleanup;
            }
            if (recognition_pid == 0 && close_recognition_fd(&recognition_pipe_fd[0]) == -1) {
                exit_code = 1;
                goto cleanup;
            }
        }

        /* Read complete rows as FFmpeg closes segments.
         * Leggi le righe complete man mano che FFmpeg chiude i segmenti. */
        if (fds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) {
            fprintf(stderr, "Error polling the segment index\n");
            exit_code = 1;
            goto cleanup;
        }
        if (fds[0].revents & POLLIN) {
            char events[4096];
            if (read(fd_notify, events, sizeof events) == -1 && errno != EINTR) {
                perror("Cannot read inotify events");
                exit_code = 1;
                goto cleanup;
            }
        }
        if (!concat_started &&
            (read_initial_csv || (fds[0].revents & POLLIN) || (fds[1].revents & POLLIN))) {
            read_initial_csv = false;
            char row[256];
            while (fgets(row, sizeof row, fp_csv) != NULL) {
                size_t len = strlen(row);
                if (len == 0 || row[len - 1] != '\n') {
                    if (len == sizeof row - 1 || fseek(fp_csv, -(long)len, SEEK_CUR) == -1) {
                        fprintf(stderr, "Cannot read an incomplete row in segments.csv\n");
                        exit_code = 1;
                        goto cleanup;
                    }
                    break;
                }

                VideoSegment segment;
                if (parse_segment(row, &segment) == -1) {
                    fprintf(stderr, "Invalid segment in segments.csv\n");
                    exit_code = 1;
                    goto cleanup;
                }
                if (!motion && buffer.count == SEGMENT_OLD_PIN &&
                    discard_oldest_segment(spool_fd, &buffer) == -1) {
                    perror("Cannot discard the oldest segment");
                    exit_code = 1;
                    goto cleanup;
                }
                segment.pinned = motion;
                add_segment(&buffer, segment);
                if (motion && count_pinned(&buffer) == event_target) {
                    break;
                }
            }
            if (ferror(fp_csv)) {
                perror("Cannot read segments.csv");
                exit_code = 1;
                goto cleanup;
            }
            clearerr(fp_csv);
        }

        /* Read motion after adding the segments already closed by FFmpeg.
         * Leggi il movimento dopo aver aggiunto gli spezzoni già chiusi da FFmpeg. */
        if (fds[1].revents & (POLLERR | POLLNVAL)) {
            fprintf(stderr, "Error polling the ONVIF listener\n");
            exit_code = 1;
            goto cleanup;
        }
        if (fds[1].revents & (POLLIN | POLLHUP)) {
            char py_buf[128];
            ssize_t n = read(pipe_fd[0], py_buf, sizeof py_buf);
            if (n == -1 && errno != EINTR) {
                perror("Cannot read from the ONVIF listener");
                exit_code = 1;
                goto cleanup;
            }
            if (n == 0) {
                fprintf(stderr, "Il listener ONVIF si è chiuso.\n");
                exit_code = 1;
                goto cleanup;
            }
            // The listener's stdout carries only MOTION lines.
            // Lo stdout del listener contiene solo righe MOTION.
            if (n > 0 && !motion && memchr(py_buf, '\n', (size_t)n) != NULL) {
                if (!event_dir_pending) {
                    if (mkdir_camera_event(archive_root, config.camera_id, event_path, sizeof event_path) == -1) {
                        perror("Impossibile creare la cartella evento");
                        exit_code = 1;
                        goto cleanup;
                    }
                    event_dir_pending = true;
                    snprintf(clip_path, sizeof clip_path, "%s/%s", event_path, clip_name);
                }
                pin_old_segments(&buffer);
                int previous = count_pinned(&buffer);
                event_target = previous + SEGMENT_NEW_PIN;
                motion = true;
                if (previous < SEGMENT_OLD_PIN) {
                    fprintf(stderr, "Storico disponibile: %d spezzoni su %d.\n",
                            previous, SEGMENT_OLD_PIN);
                }
                printf("Movimento rilevato. Attendo %d nuovi spezzoni.\n", SEGMENT_NEW_PIN);
                fflush(stdout);
            }
        }

        if (motion && !concat_started && count_pinned(&buffer) == event_target) {
            const VideoSegment *first_selected;
            if (create_event_file(segment_file_concat, &buffer, &first_selected) != 0) {
                exit_code = 1;
                goto cleanup;
            }
            if (segment_started_at(spool_fd, first_selected, clip_started_at,
                                   sizeof clip_started_at) == -1) {
                perror("Cannot estimate clip start time");
                clip_started_at[0] = '\0';
            }
            if (asprintf(&staging_path, "%s.part-XXXXXX", clip_path) == -1) {
                staging_path = NULL;
                perror("Cannot allocate the temporary MP4 path");
                exit_code = 1;
                goto cleanup;
            }
            int staging_fd = mkstemp(staging_path);
            if (staging_fd == -1) {
                perror(staging_path);
                free(staging_path);
                staging_path = NULL;
                exit_code = 1;
                goto cleanup;
            }
            if (close(staging_fd) == -1) {
                perror(staging_path);
                exit_code = 1;
                goto cleanup;
            }
            if (ffmpeg_concat_segments(&ffmpeg_concat, segment_file_concat, staging_path) != 0) {
                exit_code = 1;
                goto cleanup;
            }
            concat_started = 1;
            fds[0].fd = -1;
        }
    }

/* 10. Stop the children and release resources
 * 10. Ferma i figli e libera le risorse */
cleanup:
    /* 10.1. Send SIGTERM to the running children
     * 10.1. Invia SIGTERM ai figli in esecuzione */
    if (recognition_pid > 0 && request_child_stop(recognition_pid, "Face recognition") != 0) {
        exit_code = 1;
    }
    if (concat_started && request_child_stop(ffmpeg_concat, "FFmpeg concat") != 0) {
        exit_code = 1;
    }
    if (ffmpeg_started && request_child_stop(ffmpeg_pid, "FFmpeg") != 0) {
        exit_code = 1;
    }
    if (onvif_started && request_child_stop(onvif_pid, "ONVIF listener") != 0) {
        exit_code = 1;
    }

    /* 10.2. Close descriptors and the CSV
     * 10.2. Chiudi i descrittori e il CSV */
    if (uploader_fd != -1) {
        close(uploader_fd);
    }
    if (signal_fd != -1) {
        close(signal_fd);
    }
    if (fd_notify != -1) {
        close(fd_notify);
    }
    if (fp_csv != NULL && fclose(fp_csv) == EOF) {
        perror("Cannot close segments.csv");
        exit_code = 1;
    }
    if (pipe_fd[1] != -1 && close(pipe_fd[1]) == -1){
        perror("Cannot close the pipe write end");
        exit_code = 1;
    }
    if (pipe_fd[0] != -1 && close(pipe_fd[0]) == -1){
        perror("Cannot close the pipe read end");
        exit_code = 1;
    }
    if (close_recognition_fd(&recognition_pipe_fd[1]) == -1) {
        exit_code = 1;
    }
    if (close_recognition_fd(&recognition_pipe_fd[0]) == -1) {
        exit_code = 1;
    }

    /* 10.3. Reap the terminated children
     * 10.3. Raccogli i figli terminati */
    if (recognition_pid > 0 && reap_child(recognition_pid, "Face recognition") != 0) {
        exit_code = 1;
    }
    while (recognition_first != NULL) {
        remove_recognition_job(&recognition_first, &recognition_last);
    }
    if (concat_started && reap_child(ffmpeg_concat, "FFmpeg concat") != 0) {
        exit_code = 1;
    }
    if (ffmpeg_started && reap_child(ffmpeg_pid, "FFmpeg") != 0) {
        exit_code = 1;
    }
    if (onvif_started && reap_child(onvif_pid, "ONVIF listener") != 0) {
        exit_code = 1;
    }
    if (staging_path != NULL && unlink(staging_path) == -1 && errno != ENOENT) {
        perror(staging_path);
        exit_code = 1;
    }
    free(staging_path);
    if (event_dir_pending && rmdir(event_path) == -1 && errno != ENOENT) {
        perror(event_path);
        exit_code = 1;
    }
    if (spool_fd != -1) {
        close(spool_fd);
    }
    if (session_created && remove_segment_session(session_path) == -1) {
        perror(session_path);
        exit_code = 1;
    }
    if (db && event_store_close(&db) < 0) {
        exit_code = 1;
    }
    return exit_code;
}
