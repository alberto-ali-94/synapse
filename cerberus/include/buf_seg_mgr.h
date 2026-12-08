#ifndef CERBERUS_BUFFER_SEGMENT_MANAGER_H
#define CERBERUS_BUFFER_SEGMENT_MANAGER_H

#include <stddef.h>
#include <stdbool.h>

enum {
    SEGMENT_OLD_PIN = 1,
    SEGMENT_NEW_PIN = 3,
    SEGMENT_CAPACITY = SEGMENT_OLD_PIN + SEGMENT_NEW_PIN,
    SEGMENT_NAME_SIZE = 32
};

typedef struct {
    char filename[SEGMENT_NAME_SIZE];
    double start_s;
    double end_s;
    bool pinned;
} VideoSegment;

typedef struct {
    VideoSegment items[SEGMENT_CAPACITY];
    // Oldest slot and number of occupied slots.
    // Slot più vecchio e numero di slot occupati.
    size_t first;
    size_t count;
} SegmentBuffer;

/** @brief Appends a segment, replacing the oldest slot if the buffer is full.
 * Inserisce un segmento, sostituendo la posizione più vecchia se il buffer è pieno. */
void add_segment(SegmentBuffer *buffer, VideoSegment segment);
/** @brief Removes the oldest segment from the history buffer and its directory.
 * Elimina il segmento più vecchio dal buffer dello storico e dalla sua cartella. */
int discard_oldest_segment(int directory, SegmentBuffer *buffer);
/** @brief Writes the occupied slot indices from oldest to newest.
 * Scrive gli indici occupati dal più vecchio al più recente. */
void order_buffer(SegmentBuffer *buffer, int *ordered_buffer);
/** @brief Writes slot indices from newest to oldest, up to slots or all if slots is zero.
 * Scrive gli indici dal più recente al più vecchio, tutti se slots vale zero. */
void order_buffer_reverse(SegmentBuffer *buffer, int *reverse_buffer, int slots);
/** @brief Pins the latest pre-event segments available in the buffer.
 * Protegge gli spezzoni precedenti all'evento più recenti disponibili nel buffer. */
void pin_old_segments(SegmentBuffer *buffer);
/** @brief Releases the segments selected for a completed clip.
 * Rilascia i segmenti selezionati per una clip completata. */
void unpin_segments(SegmentBuffer *buffer);
/** @brief Returns the number of segments currently selected for the clip.
 * Restituisce il numero di segmenti selezionati per la clip. */
int count_pinned(SegmentBuffer *buffer);



#endif
