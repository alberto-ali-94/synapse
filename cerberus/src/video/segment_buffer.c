#define _POSIX_C_SOURCE 200809L
#include "video/segment_buffer.h"

#include <unistd.h>

/** @brief Appends a segment to the circular buffer, replacing the oldest entry when full.
 * Aggiunge un segmento al buffer circolare e sostituisce il più vecchio quando è pieno. */
void add_segment(SegmentBuffer *buffer, VideoSegment new_segment){
    size_t position;

    // If buffer is not full
    if(buffer->count < SEGMENT_CAPACITY){
        position = (buffer->first + buffer->count) % SEGMENT_CAPACITY;
        buffer->items[position] = new_segment;
        (buffer->count)++;
    }
    // Buffer full
    else {
        buffer->items[buffer->first] = new_segment;
        buffer->first = (buffer->first + 1) % SEGMENT_CAPACITY;
    }
}

/** @brief Counts the selected items among the occupied slots.
 * Conta i segmenti selezionati tra le posizioni occupate. */
int count_pinned(SegmentBuffer *buffer){
    int total = 0;
    int ordered[SEGMENT_CAPACITY];
    order_buffer(buffer, ordered);
    for (size_t i = 0; i < buffer->count; i++){
        if(buffer->items[ordered[i]].pinned){
            total++;
        }
    }
    return total;
}


/** @brief Writes the occupied indices in chronological order.
 * Scrive gli indici occupati in ordine cronologico. */
void order_buffer(SegmentBuffer *buffer, int *ordered_buffer){
    for(size_t i=0; i < buffer->count; i++){
        ordered_buffer[i] = (buffer->first + i) % SEGMENT_CAPACITY;
    }
}

/** @brief Writes indices from newest to oldest. Pass 0 for all occupied slots.
 * Scrive gli indici dal più recente al più vecchio. Passa 0 per tutti gli slot occupati. */
void order_buffer_reverse(SegmentBuffer *buffer, int *reverse_buffer, int slots){
    size_t limit = (slots > 0) ? (size_t)slots : SEGMENT_CAPACITY;
    
    for (size_t i=0; i < buffer->count && i < limit; i++){
        reverse_buffer[i] = (buffer->first + buffer->count-1-i) % SEGMENT_CAPACITY;
    }
}

/** @brief Marks the most recent pre-event segments for inclusion in the clip.
 * Seleziona per la clip gli spezzoni più recenti precedenti all’evento. */
void pin_old_segments(SegmentBuffer *buffer){
    int reverse[SEGMENT_OLD_PIN];
    order_buffer_reverse(buffer, reverse, SEGMENT_OLD_PIN);
    for (size_t i = 0; i < buffer->count && i < SEGMENT_OLD_PIN; i++){
        buffer->items[reverse[i]].pinned = true;
    }
}

/** @brief Clears the clip selection from all occupied buffer slots.
 * Cancella la selezione della clip da tutte le posizioni occupate del buffer. */
void unpin_segments(SegmentBuffer *buffer)
{
    for (size_t i = 0; i < buffer->count; i++) {
        size_t position = (buffer->first + i) % SEGMENT_CAPACITY;
        buffer->items[position].pinned = false;
    }
}

/** @brief Deletes the oldest segment file before advancing the history buffer.
 * Elimina il file del segmento più vecchio prima di aggiornare il buffer dello storico. */
int discard_oldest_segment(int directory, SegmentBuffer *buffer)
{
    VideoSegment *oldest = &buffer->items[buffer->first];
    if (unlinkat(directory, oldest->filename, 0) == -1) {
        return -1;
    }
    buffer->first = (buffer->first + 1) % SEGMENT_CAPACITY;
    buffer->count--;
    return 0;
}
