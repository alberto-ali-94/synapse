#ifndef CERBERUS_CORE_IO_H
#define CERBERUS_CORE_IO_H
#include <stdbool.h>
#include <stddef.h>

typedef struct {
    char buf[5];
    size_t used;
    int discarding;
} input_state;


/**
 * @brief Stampa su stdout il logo testuale del Cerbero e il nome CERBERUS.
 * @note Mantiene spazi e righe del disegno, poi esegue fflush(stdout).
 * Richiede un terminale UTF-8 con font monospaziato e almeno 71 colonne.
 * Non cancella lo schermo e non viene chiamata automaticamente.
 * Non riceve parametri e non restituisce un esito degli errori di output.
 */
void print_cerberus_logo(void);

/** @brief Prints the Control Center command menu.
 * Stampa il menu dei comandi del Control Center. */
void print_menu(void);
/** @brief Initializes the state used to read a line from stdin.
 * Inizializza lo stato per leggere una riga da stdin. */
void init_input(input_state *state);
/** @brief Accumulates temperature input and returns 1 for a number, 0 to continue, or -1 on EOF or error.
 * Accumula l’input della temperatura. Restituisce 1 per un numero, 0 per continuare o -1 in caso di EOF o errore. */
int read_input(input_state *state, int *output);
/** @brief Reads an integer from stdin and returns the scanf result.
 * Legge un intero da stdin e restituisce l’esito di scanf. */
int read_integer(int *p);
/** @brief Converts a newline-terminated decimal string to an int.
 * Converte in un int una stringa decimale terminata da un carattere di nuova riga. */
int str_to_int(char *str, int *result);
/** @brief Clears the terminal and returns the cursor to its starting position.
 * Pulisce il terminale e riporta il cursore alla posizione iniziale. */
void clear_screen(void);

#define RECOGNITION_LIMIT (256u * 1024u)
typedef struct {
    char json[RECOGNITION_LIMIT + 1];
    size_t used;
    bool overflow;
} RecognitionOutput;

/** @brief Closes the recognition pipe descriptor and resets it to -1.
 * Chiude il descrittore della pipe di riconoscimento e lo reimposta a -1. */
int close_recognition_fd(int *fd);

/** @brief Reads one chunk of recognition output and closes the descriptor on EOF.
 * Legge un blocco di output del riconoscimento e chiude il descrittore a fine file. */
int read_recognition(int *fd, RecognitionOutput *out);

#endif
