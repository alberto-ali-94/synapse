#include <stdio.h>
#include <stdlib.h>
#include <spawn.h>
#include <errno.h> 
#include <string.h>
#include <sys/wait.h>
#include "child_process.h"
#include "ffmpeg_video.h"
#include "buf_seg_mgr.h"

// Avviamo ffmpeg -rtsp_transport tcp -i "$RTSP_URL"
// char *python_path = "/home/pi/projects/synapse/cerberus/.venv/bin/python";

extern char **environ;

/** @brief Starts the continuous FFmpeg segmenter and returns its PID to the caller.
 * Avvia il segmentatore FFmpeg continuo e restituisce il PID al chiamante. */
int start_rtsp_segmenter(pid_t *pid, char *rtsp_url, char *csv_path, char *segment_pattern)
{
    char *args[] = {
        "ffmpeg",
        "-hide_banner", "-loglevel", "error", "-nostats", "-nostdin",
        "-rtsp_transport", "tcp", "-timeout", "5000000",
        "-i", rtsp_url,
        "-map", "0:v:0", "-c:v", "copy",
        "-f", "segment", "-segment_format", "mpegts", "-segment_time", "1",
        "-segment_list_type", "csv",
        "-segment_list", csv_path,
        segment_pattern,
        NULL
    };
    return run_child_pd(pid, "ffmpeg", args, 0, NULL);
}

/** @brief Records five seconds from RTSP to an MP4. Returns 0 on success.
 * Registra cinque secondi da RTSP in un MP4. Restituisce 0 in caso di successo. */
int record_rtsp_clip(char *rtsp_url, char *output_path){
    int rc;
    pid_t child_pid;
    
    
    char *args[] = {
        "ffmpeg",
        "-rtsp_transport", "tcp",
        "-i", rtsp_url,
        "-map", "0:v:0",
        "-t", "5",
        "-c:v", "copy",
        "-hide_banner", "-loglevel", "error", "-nostats", "-nostdin",
        output_path,
        NULL
    };
    rc = posix_spawnp(&child_pid, "ffmpeg", NULL, NULL, args, environ);
    if (rc != 0){
        fprintf(stderr, "Cannot FFmpeg: %s\n", strerror(rc));
        return 1;
    }
    int child_status;
    pid_t waited;
    do {
        waited = waitpid(child_pid, &child_status, 0);
    } while (waited == -1 && errno == EINTR);

    if (waited == -1){
            perror("Cannot wait");
            return -1;
        } else if (WIFSIGNALED(child_status)){
            fprintf(stderr, "FFmpeg terminated by signal %d\n", WTERMSIG(child_status));
            return -1;
        } else if (!WIFEXITED(child_status)){
            fprintf(stderr, "FFmpeg did not exit normally\n");
            return -1;
        } else if (WEXITSTATUS(child_status) != 0){
            fprintf(stderr, "FFmpeg failed with exit code %d\n", WEXITSTATUS(child_status));
            return -1;
        }


    return 0;
}


/** @brief Writes a concat list containing the selected segments. Returns 0 on success.
 * Scrive la lista concat dei segmenti selezionati. Restituisce 0 in caso di successo. */
int create_event_file(char *file_path, SegmentBuffer *buffer){
    FILE *fp = fopen(file_path,"w");
    if (fp == NULL){
        perror(file_path);
        return 1;
    }
    int ordered[SEGMENT_CAPACITY];
    order_buffer(buffer, ordered);
    // header
    int failed = fprintf(fp,"ffconcat version 1.0\n") < 0;
    for(size_t i = 0; i < buffer->count && !failed; i++){
        VideoSegment *segment = &buffer->items[ordered[i]];
        if(segment->pinned){
            failed = fprintf(fp,"file '%s'\n",segment->filename) < 0;
        }
    }
    if (fclose(fp) == EOF || failed) {
        fprintf(stderr, "Cannot write concat list %s\n", file_path);
        return 1;
    }
    return 0;
}

/** @brief Starts concatenation and writes the PID. The caller checks the exit status.
 * Avvia la concatenazione e scrive il PID. Il chiamante verifica lo stato di uscita. */
int ffmpeg_concat_segments(pid_t *pid, char *file_path, char *output_path){
    char *args[] = {
        "ffmpeg",
        "-hide_banner", "-loglevel", "error", "-nostats", "-nostdin", "-y",
        "-f", "concat", "-safe", "1", "-i", file_path,
        "-map", "0:v:0", "-c:v", "copy", "-f", "mp4",
        output_path,
        NULL
    };
    return run_child_pd(pid, "ffmpeg", args, 0, NULL);
}

/** @brief Parses a complete FFmpeg index row in place into a segment with timestamps.
 * Legge una riga completa dell’indice FFmpeg, modificandola in loco, e restituisce nome e tempi del segmento. */
int parse_segment(char *row, VideoSegment *segment)
{
    char *comma = strchr(row, ',');
    if (comma == NULL || comma == row || (size_t)(comma - row) >= sizeof segment->filename) {
        return -1;
    }
    *comma = '\0';
    if (strchr(row, '/') != NULL || strcmp(row, ".") == 0 || strcmp(row, "..") == 0) {
        return -1;
    }

    char *start = comma + 1;
    char *end;
    segment->start_s = strtod(start, &end);
    if (end == start || *end != ',') {
        return -1;
    }
    start = end + 1;
    segment->end_s = strtod(start, &end);
    if (end == start || *end != '\n') {
        return -1;
    }

    strcpy(segment->filename, row);
    segment->pinned = false;
    return 0;
}

