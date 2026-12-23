#include "core/io.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <unistd.h>
#include <errno.h>
#include <limits.h>

/** @brief Prints the Cerberus logo to stdout and flushes the stream.
 * Stampa il logo di Cerberus su stdout e svuota il buffer di output. */
void print_cerberus_logo(void) {
    /* Keep the terminal dependency local to this function. */
    #include <sys/ioctl.h>

    static const char *const lines[] = {
        "   ░░           ░                  ░░░░░",
        "   ▒▒          ░▓                ░▓▓███▓▓▒░",
        "   ▒▒▒░   ░░  ░▒▓░  ░░░░       ▒▓▓▓░  ░▒▓██░",
        "   ▒▓▓█▒▓▓▓█▒▓▓▒▒▒   ░░▒▒░░░░▒▓▓▒░      ░▓█▓",
        "   ▓▓▓██████▓▓▒█▓▓░     ▒▓▓▓▓▓▒▒▒▒▒▒░░░░▓██▓",
        "  ▒▓▓▓▓▓▓█▒▓████▓░▒        ░▒▓████▓███████▓░",
        "  ▓██▓▓▓▓▓▒██████▓▒░▒ ░░░▒▓██████▒▒▓████▓░",
        "  ░░▒▒▓▒▒░▒▓████▓▓█░▓░▒█████████▒▓▓▓█████▒",
        "     ░▒▒▒▒▓▓███▓▓██▒▓▒▒▒███████▒▓▒▒▒██████▒",
        " ░ ░▒▒▒▒▒▓▓▓▓▒░████▒██▓▓▒▓████▓▓█▒▓░███████░",
        " ▒▒▒▒▒▒▒░░▒▓▓▓▒████░▓█▒██▓▓████▒▓█▓▒███████▓░",
        " ▓▒▓░░░▒▒▒█▒▓▓▓▓██▓▓▓███▒▓▓▓███▓▓▓▓▒▓███████░",
        " ▓▓▒▓▓▓███▓▓▒▒▓▒███████▓▒▒▒▒▒▒▒▒▓▓▒░ ▒▓█████▒",
        " ▒▓▒▓█████▓█▒░▒▓█▓██████▓▓▒▒▒▒▒▒██▓░  ░▒▓███▓░",
        " ▒▒▒▓▓█████▓████████████▓█▒▒▒▒▒▒▒███▒    ░▒███░",
        "  ░░▓█████▓▓▒▓████████████████▓░ ▒██▓░     ░▓█▓",
        "   ░▒▒▒▒▒▒▒▒░▒▓██▓███▓▒██████▓░  ▓█▒        ░██▓░",
        "    ░▒▒▒▒▒▒▓▓▓▒░░░░░░  ░▓████▒░▒███░         ▓██▒",
        "     ░▒▓███▓▒░          ▒███▓░▒▓▓▓▒         ░████▒",
        "     ░░▓██▒             ▒██▓                ░▒▒▓▓▒",
        "  ░░▒▓███▓              ▒██▓",
        " ░▓▓█▓█▓▒              ░███▓",
        "  ░░▒░░              ░▓████▒",
        "                   ░▓▓████▓░",
        "                  ░░▒▒▒▓▒▓░",
        "                        ░",
        "",
        " █████ █████ ████  ████  █████ ████  █   █ █████",
        " █     █     █   █ █   █ █     █   █ █   █ █",
        " █     ████  ████  ████  ████  ████  █   █ █████",
        " █     █     █  █  █   █ █     █  █  █   █     █",
        " █████ █████ █   █ ████  █████ █   █  ███  █████",
    };
    struct winsize terminal = {0};
    size_t columns = 80;
    size_t width = 0;

    if (ioctl(STDOUT_FILENO, TIOCGWINSZ, &terminal) == 0 &&
        terminal.ws_col > 0) {
        columns = terminal.ws_col;
    }

    for (size_t i = 0; i < sizeof(lines) / sizeof(lines[0]); ++i) {
        size_t length = 0;
        for (const unsigned char *p = (const unsigned char *)lines[i]; *p; ++p) {
            if ((*p & 0xc0) != 0x80) {
                ++length;
            }
        }
        if (length > width) {
            width = length;
        }
    }

    putchar('\n');
    if (columns < width) {
        static const char name[] = "CERBERUS";
        size_t length = sizeof(name) - 1;
        if (length > columns) {
            length = columns;
        }
        printf("%*s%.*s\n", (int)((columns - length) / 2), "",
               (int)length, name);
    } else {
        int padding = (int)((columns - width) / 2);
        for (size_t i = 0; i < sizeof(lines) / sizeof(lines[0]); ++i) {
            printf("%*s%s\n", padding, "", lines[i]);
        }
    }
    putchar('\n');
    fflush(stdout);
}

/** @brief Prints the Control Center command menu.
 * Stampa il menu dei comandi del Control Center. */
void print_menu(void){
    printf("========================================\n");
    printf("\tRASPBERRY CONTROL CENTER\t\n");
    printf("========================================\n\n");
}

/** @brief Initializes the state used to read a line from stdin.
 * Inizializza lo stato per leggere una riga da stdin. */
void init_input(input_state *state){
    state->used = 0;
    state->discarding = 0;
    state->buf[0] = '\0';
}

/** @brief Accumulates temperature input and returns 1 for a number, 0 to continue, or -1 on EOF or error.
 * Accumula l’input della temperatura. Restituisce 1 per un numero, 0 per continuare o -1 in caso di EOF o errore. */
int read_input(input_state *state, int *output){
    size_t ctr = 0;
    int flg = 0;
    ssize_t n;
    int rc;

    n = read(0, &((*state).buf[(*state).used]), sizeof((*state).buf)-(*state).used-1);
        if(n > 0){
            (*state).used += n;
            ctr = 0;
            while(ctr < (*state).used){
                if((*state).buf[ctr] == '\n'){
                        flg = 1;
                }
                ctr++;
            }
            (*state).buf[(*state).used] = '\0';

            if(flg && !(*state).discarding){
                // Success branch: input was received successfully; no further action is needed before returning 
                rc = str_to_int((*state).buf, output);
                if (rc == -1){
                    (*state).used = 0;
                    return 0;
                }
                (*state).used = 0; 
                return 1;
            }
            // The rejected line has not ended: discard this block and stay in discard mode.
            else if(!flg && (*state).discarding){
                printf("Discarding the rest of the invalid temperature line...\n");
                (*state).used = 0;
                return 0;
            }
            // The rejected line has reached its newline: reset the state for a new line.
            else if(flg && (*state).discarding){
                printf("Invalid temperature line fully discarded. Ready for a new temperature.\n");
                (*state).discarding = 0;
                flg = 0;
                (*state).used = 0; 
                return 0;
            }
            // No newline yet, but space remains: keep the accumulated bytes for the next read.
            else if((*state).used < (sizeof((*state).buf) - 1)){
                printf("Temperature line incomplete: waiting for the remaining characters or Enter.\n");
                return 0;
            }
            else {
                (*state).discarding = 1;
                (*state).used = 0; 
                printf("Invalid temperature: enter at most 3 characters before pressing Enter. Discarding this line.\n");
                return 0;
            }
                        
        }else if(n == -1){
            perror("Error in read()");
            return -1;
        }else{
            printf("End of keyboard input (EOF). Shutting down.\n");
            return -1;
        }   
}

/** @brief Reads an integer from stdin and returns the scanf result.
 * Legge un intero da stdin e restituisce l’esito di scanf. */
int read_integer(int *p){
    return scanf("%d",p);
}

/** @brief Converts a newline-terminated decimal string to an int.
 * Converte in un int una stringa decimale terminata da un carattere di nuova riga. */
int str_to_int(char *str, int *result){
    long i;
    char *eob;

    errno = 0;
    i = strtol(str, &eob, 10);
    if(errno == ERANGE){
        printf("Number outside the range of long.\n");
        return -1;
    }
    // Compare the two pointers: if they point to the same byte, eob did not move and no conversion occurred.
    if (str == eob){ 
        printf("No Number found!\n");
        return -1;
    }else if (*eob != '\n'){
       printf("Invalid temperature: unexpected character after the number.\n");
       return -1; 
    }
    else if(i < INT_MIN || i > INT_MAX){
        printf("Can't convert the input in int variable\n");
        return -1;
    }  
    else{
        *result = (int)i;
        return 0;
    }
}

/** @brief Clears the terminal and returns the cursor to its starting position.
 * Pulisce il terminale e riporta il cursore alla posizione iniziale. */
void clear_screen(void) {
    printf("\033[2J\033[H");
    fflush(stdout);
    // \033     --> ESC character, alert the terminal the beginning of a control sequence
    // [2J      --> clear the visible area
    // [H       --> bring the cursor in the upper right corner
}

/** @brief Closes the recognition pipe and resets its descriptor to -1. Returns 0 or -1 on error.
 * Chiude la pipe di riconoscimento e reimposta il descrittore a -1. Restituisce 0 o -1 in caso di errore. */
int close_recognition_fd(int *fd)
{
    if (*fd == -1) {
        return 0;
    }
    int rc = close(*fd);
    *fd = -1;
    if (rc == -1) {
        perror("Cannot close recognition pipe descriptor");
    }
    return rc;
}

/** @brief Reads one recognition chunk per call, draining oversized responses and closing the descriptor at EOF.
 * Legge un blocco di output del riconoscimento per chiamata, consuma le risposte oltre il limite e chiude il descrittore a fine file. */
int read_recognition(int *fd, RecognitionOutput *out)
{
    char chunk[8192];
    ssize_t n = read(*fd, chunk, sizeof chunk);
    if (n < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) return 0;
        perror("Cannot read recognition output");
        return -1;
    }
    if (n == 0) return close_recognition_fd(fd);
    if ((size_t)n > RECOGNITION_LIMIT - out->used) out->overflow = true;
    if (!out->overflow) {
        memcpy(out->json + out->used, chunk, (size_t)n);
        out->used += (size_t)n;
        out->json[out->used] = '\0';
    }
    return 0;
}
