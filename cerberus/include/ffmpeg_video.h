#ifndef CERBERUS_FFMPEG_VIDEO_H
#define CERBERUS_FFMPEG_VIDEO_H

#include <sys/types.h>
#include "buf_seg_mgr.h"


/** @brief Starts FFmpeg in the background to write RTSP segments and their CSV index.
 * Avvia FFmpeg in background per scrivere gli spezzoni RTSP e il loro indice CSV. */
int start_rtsp_segmenter(pid_t *pid, char *rtsp_url, char *csv_path, char *segment_pattern);

/** @brief Records five seconds from RTSP to an MP4. Returns 0 on success.
 * Registra cinque secondi da RTSP in un MP4. Restituisce 0 in caso di successo. */
int record_rtsp_clip(char *rtsp_url, char *output_path);

/** @brief Writes selected segments from oldest to newest. Returns 0 on success.
 * Scrive i segmenti selezionati dal più vecchio al più recente. Restituisce 0 in caso di successo. */
int create_event_file(char *file_path, SegmentBuffer *buffer);

/** @brief Starts the concat process. Returns 0 on launch and writes its PID to pid.
 * Avvia il processo di concatenazione. Restituisce 0 all'avvio e scrive il PID in pid. */
int ffmpeg_concat_segments(pid_t *pid, char *file_path, char *output_path);

/** @brief Parses an FFmpeg CSV row in place. Returns 0 on success or -1 for an invalid row.
 * Analizza una riga CSV di FFmpeg modificandola. Restituisce 0 in caso di successo o -1 se non valida. */
int parse_segment(char *row, VideoSegment *segment);


#endif
