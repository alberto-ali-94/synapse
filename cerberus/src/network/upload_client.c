#include <stdio.h>
#include <curl/curl.h>
#include "network/upload_client.h"

/** @brief Sends event metadata and MP4 to the upload server via multipart PUT and reports the HTTP status. Returns 0 when the transfer completes, nonzero on error.
 * Invia al server di upload i metadati dell'evento e la clip MP4 tramite PUT multipart e restituisce lo stato HTTP in http_status. Restituisce 0 se il trasferimento termina, un valore diverso da zero in caso di errore. */
int send_event(
    const char *upload_url,
    const char *event_id,
    const char *metadata_json,
    const char *clip_path,
    long *http_status
){

    if(upload_url == NULL || upload_url[0] == '\0'){
        fprintf(stderr,"Error: upload URL not a valid string\n");
        return -1;
    }
    if(event_id == NULL || event_id[0] == '\0'){
        fprintf(stderr, "Error: event identifier not a valid string\n");
        return -1;
    }
    if(metadata_json == NULL || metadata_json[0] == '\0'){
        fprintf(stderr, "Error: Metadata json not a valid string\n");
        return -1;
    }
    if(clip_path == NULL || clip_path[0] == '\0'){
        fprintf(stderr, "Error: path clip not a valid string\n");
        return -1;
    }    
    if(http_status == NULL){
        fprintf(stderr,"Error: http_status is not a valid pointer\n");
        return -1;
    }

    *http_status = 0;

    char event_url[4096];
    int n = snprintf(event_url, sizeof(event_url),"%s/events/%s", upload_url, event_id);
    if (n<0){
        fprintf(stderr, "Error: Formatting error\n");
        return -1;
    }
    if ((size_t)n >= sizeof(event_url)){
        fprintf(stderr, "Error: Buffer size\n");
        return -1;
    }

    CURL *curl;
    CURLcode res;
    curl_mime *mime = NULL;
    curl_mimepart *curl_metadata_part = NULL;
    curl_mimepart *curl_file_part = NULL;
    int exit_code = 0;

    res = CURLE_OK;

    curl = curl_easy_init();
    if(curl == NULL){
        fprintf(stderr, "Errore curl_easy_init()\n");
        exit_code = -1;
        goto cleanup;
    }
    res=curl_easy_setopt(curl, CURLOPT_URL, event_url);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    res=curl_easy_setopt(curl, CURLOPT_CUSTOMREQUEST, "PUT");
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    res=curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 5L);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    res=curl_easy_setopt(curl, CURLOPT_TIMEOUT, 10L);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }

    // --------- DA SPOSTARE SU MAIN ------------
    mime = curl_mime_init(curl);
    if(mime == NULL){
        fprintf(stderr, "Errore curl_mime_init()\n");
        exit_code = -1;
        goto cleanup;
    }

    // ---------------------------------------------

    // Creazione multipart metadata
    curl_metadata_part = curl_mime_addpart(mime);
    if(curl_metadata_part == NULL){
        fprintf(stderr, "Errore curlmime_addpart()\n");
        exit_code = -1;
        goto cleanup;
    }
    res = curl_mime_name(curl_metadata_part, "metadata");
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    res = curl_mime_data(curl_metadata_part, metadata_json, CURL_ZERO_TERMINATED);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }

    // Creazione multipart clip
    curl_file_part = curl_mime_addpart(mime);
    if(curl_file_part == NULL){
        fprintf(stderr, "Errore curlmime_addpart()\n");
        exit_code = -1;
        goto cleanup;
    }
    res = curl_mime_name(curl_file_part, "clip");
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    res = curl_mime_filedata(curl_file_part, clip_path);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    res = curl_mime_type(curl_file_part, "video/mp4");
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }


    res = curl_easy_setopt(curl,CURLOPT_MIMEPOST,mime);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }

    res = curl_easy_perform(curl);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    // long http_status = 0;
    res = curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, http_status);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    printf("\nHTTP status: %ld\n", *http_status);





    cleanup:
    if(res != CURLE_OK){
        fprintf(stderr,"Error: %s\n", curl_easy_strerror(res));
    }
    if(mime != NULL){
        curl_mime_free(mime);
    }
    if(curl != NULL){
        curl_easy_cleanup(curl);
    }
    return exit_code;
}



