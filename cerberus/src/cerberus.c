#define _POSIX_C_SOURCE 200809L

#include <stdio.h>       // printf, fprintf, perror
#include <poll.h>        // poll, struct pollfd, POLLIN...
#include <unistd.h>      // read, ssize_t, pipe()
#include <errno.h>       // errno, EINTR
#include <string.h>      // strerror
#include <stdlib.h>
#include <stdint.h>
#include <io.h>
#include <linux/gpio.h>  // strutture e costanti GPIO
#include "gpio.h" // helper del progetto
#include "camera.h"
#include "acquire_frame.h"
#include <spawn.h>
#include <sys/wait.h>
#include <sys/signalfd.h>
#include <signal.h>


extern char **environ;
static int run_face_recognition(char *path, char *args[]){
    int rc;
    int exit_code = 0;
    pid_t child_pid;
    int child_started = 0;
    FILE *stream_read_child = NULL;
    int pipe_fd[2] = {-1, -1};
    posix_spawn_file_actions_t actions;
    int actions_initialized = 0;

    if (pipe(pipe_fd) == -1){
        perror("Cannot create Python stdout pipe");
        exit_code = 1;
        goto clean_up;
    }
    rc = posix_spawn_file_actions_init(&actions);
    if (rc != 0){
        fprintf(stderr, "Cannot initialize Python spawn actions: %s\n", strerror(rc));
        exit_code = 1;
        goto clean_up;
    }
    actions_initialized = 1;

    rc = posix_spawn_file_actions_addclose(&actions, pipe_fd[0]);
    if (rc != 0){
        fprintf(stderr, "Cannot schedule closing the pipe read end in Python: %s\n", strerror(rc));
        exit_code = 1;
        goto clean_up;
    }
    rc = posix_spawn_file_actions_adddup2(&actions, pipe_fd[1], STDOUT_FILENO);
    if (rc != 0){
        fprintf(stderr, "Cannot schedule redirecting Python stdout: %s\n", strerror(rc));
        exit_code = 1;
        goto clean_up;
    }
    if (pipe_fd[1] != STDOUT_FILENO){
        rc = posix_spawn_file_actions_addclose(&actions, pipe_fd[1]);
        if (rc != 0){
            fprintf(stderr, "Cannot schedule closing the pipe write end in Python: %s\n", strerror(rc));
            exit_code = 1;
            goto clean_up;
        }
    }

    rc = posix_spawn(&child_pid, path, &actions, NULL, args, environ);
    if (rc != 0){
        fprintf(stderr, "Cannot start face recognition with %s: %s\n", path, strerror(rc));
        exit_code = 1;
        goto clean_up;
    }
    child_started = 1;

    // Close the parent's write end before reading so EOF can arrive.
    rc = close(pipe_fd[1]);
    pipe_fd[1] = -1;
    if (rc == -1){
        perror("Cannot close the parent's pipe write end");
        exit_code = 1;
        goto clean_up;
    }

    stream_read_child = fdopen(pipe_fd[0], "r");
    if (stream_read_child == NULL){
        perror("Cannot open a stream for Python stdout");
        exit_code = 1;
        goto clean_up;
    }
    pipe_fd[0] = -1; // The stream now owns this descriptor.

    char line[128];
    while (fgets(line, sizeof line, stream_read_child) != NULL){
        printf("[C RECEIVED] %s", line);
    }
    if (ferror(stream_read_child)){
        perror("Cannot read Python stdout");
        exit_code = 1;
    }

clean_up:
    if (actions_initialized){
        rc = posix_spawn_file_actions_destroy(&actions);
        if (rc != 0){
            fprintf(stderr, "Cannot destroy Python spawn actions: %s\n", strerror(rc));
            exit_code = 1;
        }
    }
    if (pipe_fd[1] != -1 && close(pipe_fd[1]) == -1){
        perror("Cannot close the pipe write end");
        exit_code = 1;
    }
    if (stream_read_child != NULL && fclose(stream_read_child) == EOF){
        perror("Cannot close the Python stdout stream");
        exit_code = 1;
    }
    if (pipe_fd[0] != -1 && close(pipe_fd[0]) == -1){
        perror("Cannot close the pipe read end");
        exit_code = 1;
    }

    // Reap Python even if reading its output failed.
    if (child_started){
        int child_status;
        pid_t waited;
        do {
            waited = waitpid(child_pid, &child_status, 0);
        } while (waited == -1 && errno == EINTR);

        if (waited == -1){
            perror("Cannot wait for Python");
            exit_code = 1;
        } else if (WIFSIGNALED(child_status)){
            fprintf(stderr, "Python terminated by signal %d\n", WTERMSIG(child_status));
            exit_code = 1;
        } else if (!WIFEXITED(child_status)){
            fprintf(stderr, "Python did not exit normally\n");
            exit_code = 1;
        } else if (WEXITSTATUS(child_status) != 0){
            fprintf(stderr, "Python failed with exit code %d\n", WEXITSTATUS(child_status));
            exit_code = 1;
        }
    }
    /*if (exit_code == 0){
        printf("Python completed successfully\n");
    }*/
    return exit_code;
}

int main(int argc, char *argv[]){
    // Set the default before libcamera initializes; preserve an explicit override.
    if (setenv("LIBCAMERA_LOG_LEVELS", "*:ERROR", 0) == -1) {
        perror("Cannot configure libcamera loggin\n");
        return EXIT_FAILURE;
    }

    struct gpiochip_info info = {0};          
    struct gpio_v2_line_request request = {0};
    request.fd = -1;
    struct gpio_v2_line_event event = {0};
    struct pollfd fds[2] = {0};
    int lines[] = {18};
    int ready, rc;
    char *path = (argc == 2) ? argv[1] : "images/captured/camera-frame.ppm";
    ssize_t n;
    int exit_value = 0;
    int num_lines = 1;
    int fd_controller;
    // Building string to call face_detection.py
    char *python_path = "/home/pi/projects/synapse/cerberus/.venv/bin/python";
    char *python_args[] = {
        python_path,
        "src/face_recognition.py",
        path,
        NULL
    };
    
    // Setting to handle SIGINT and SIGTERM
    sigset_t set;
    struct signalfd_siginfo signal_info;
    rc = sigemptyset(&set);
    if (rc == -1){
        perror("Failed setting up signal set");
        return 1;
    }
    rc = sigaddset(&set, SIGINT);
    if (rc == -1){
        perror("Failed setting signal SIGINT");
        return 1;
    }
    rc = sigaddset(&set, SIGTERM);
    if (rc == -1){
        perror("Failed setting signal SIGTERM");
        return 1;
    }
    
    rc = sigprocmask(SIG_BLOCK, &set, NULL);
    if (rc == -1){
        perror("Failed block SIGINT and SIGTERM");
        return 1;
    }

    int sfd = signalfd(-1, &set, SFD_CLOEXEC);
    if (sfd == -1){
        perror("Failed creating new FD to handle signals");
        return 1;
    }




    print_cerberus_logo();

    //Initializing the request configuration flags for the movement sensor
    request.config.flags = GPIO_V2_LINE_FLAG_INPUT |
    GPIO_V2_LINE_FLAG_BIAS_DISABLED |
    GPIO_V2_LINE_FLAG_EDGE_RISING |
    GPIO_V2_LINE_FLAG_EDGE_FALLING;


    //Opening of the GPIO
    fd_controller = GPIO_CONNECTION(&info, &request,lines,num_lines);
    if(fd_controller == -1){
        perror("Failed to open GPIO");
        exit_value = 1;
        goto closing;
	}

    fds[0].fd = request.fd;
    fds[0].events = POLLIN;
    fds[1].fd = sfd;
    fds[1].events = POLLIN;

    printf("System armed!\n");
    while(1){
        fds[0].revents = 0;

        
        ready = poll(fds, 2, -1);
        if (ready == -1 && errno == EINTR){
            continue;
        }
        if (ready == -1){
            fprintf(stderr, "Waiting for monitored events with poll failed: %s\n", strerror(errno));
            exit_value = 30;
            goto closing;
        }

        if(fds[1].revents & POLLERR){
            fprintf(stderr, "Signal fd reported POLLERR\n");
            exit_value = 63;
            goto closing;
        }else if(fds[1].revents & POLLNVAL){
            fprintf(stderr, "GPIO descriptor reported POLLNVAL\n");
            exit_value = 64;
            goto closing;
        }else if(fds[1].revents & POLLIN){
            do {
                n = read(sfd, &signal_info, sizeof(signal_info));
            } while (n == -1 && errno == EINTR);
            

            if(n == -1){
                perror("Error receiving signal");
                exit_value = 69;
                goto closing;
            }
            if(n != (ssize_t)sizeof(signal_info)){
                fprintf(stderr,"Incomplete read");
                exit_value = 69;
                goto closing;
            }
            printf("Received [%u]\n",signal_info.ssi_signo);
            printf(" --> sent from PID [%u]\n", signal_info.ssi_pid);
            
            if(signal_info.ssi_signo == SIGINT || signal_info.ssi_signo == SIGTERM){
                goto closing;
            }


        }else if(fds[1].revents & POLLHUP){
            fprintf(stderr, "Signal FD reported POLLHUP\n");
            exit_value = 67;
            goto closing;
        }

        if(fds[0].revents & POLLERR){
            fprintf(stderr, "GPIO descriptor reported POLLERR\n");
            exit_value = 33;
            goto closing;  
        }else if(fds[0].revents & POLLNVAL){
            fprintf(stderr, "GPIO descriptor reported POLLNVAL\n");
            exit_value = 34;
            goto closing;
        }else if(fds[0].revents & POLLIN){
            do {
                n = read(request.fd, &event, sizeof(event));
            } while (n == -1 && errno == EINTR);
            if(n == -1){
                fprintf(stderr, "Reading GPIO event failed: %s\n", strerror(errno));
                exit_value = 35;
                goto closing;
            }
            if(n == (ssize_t)sizeof(event)){
                if (event.id == GPIO_V2_LINE_EVENT_RISING_EDGE) {
                    //printf("Sensore: passaggio da BASSO ad ALTO\n");
                    rc = acquire_and_save_frame(path);
                    if(rc != 0){
                        exit_value = 99;
                        goto closing;
                    }
                    // Call face_detection.py
                    printf("Starting face detection & recognition...\n");
                    rc = run_face_recognition(python_path, python_args);
                    if (rc == 0){
                        //printf("Face detection completed\n");
                    } else {
                        fprintf(stderr, "Face detection failed.\n");
                        exit_value = 91;
                        goto closing;
                    }
                } else if (event.id == GPIO_V2_LINE_EVENT_FALLING_EDGE) {
                    //printf("Sensore: passaggio da ALTO a BASSO\n");
                }
            }
            else { //Incomplete GPIO event read
                fprintf(stderr, "[E036] GPIO event: received %zd bytes, expected %zu\n", n, sizeof event);
                exit_value = 36;
                goto closing;
            }
        }else if(fds[0].revents & POLLHUP){
            fprintf(stderr, "GPIO descriptor reported POLLHUP\n");
            exit_value = 37;
            goto closing;
        }
    }


    closing:
        if(sfd != -1){
            if(close_fd(sfd) == -1){
                fprintf(stderr, "Closing Signal FD failed: %s\n", strerror(errno));
                if (exit_value == 0) exit_value = 94;
            }
            sfd = -1;
        }
        
        if (request.fd != -1){
            if (close_fd(request.fd) == -1){
                fprintf(stderr, "Closing GPIO line descriptor failed: %s\n", strerror(errno));
                if (exit_value == 0) exit_value = 92;
            }
            request.fd = -1;
        }
        if (fd_controller != -1){
            if (close_fd(fd_controller) == -1){
                fprintf(stderr, "Closing GPIO controller descriptor failed: %s\n", strerror(errno));
                if (exit_value == 0) exit_value = 93;
            }
            fd_controller = -1;
        }
        return exit_value;

}
