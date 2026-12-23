#include <stdio.h>
#include <curl/curl.h>
#include "network/upload_client.h"


static const char metadata[] = "{\"type\":\"motion\"}";
/** @brief Runs the standalone upload test with an event URL and clip path, accepting HTTP 200 or 201 as confirmation.
 * Esegue la prova autonoma di caricamento con URL dell'evento e percorso della clip, accettando HTTP 200 o 201 come conferma. */
int main(int argc, char **argv){
    if (argc != 3) {
        fprintf(stderr, "Usage: %s EVENT_URL CLIP_PATH\n", argv[0]);
        return 1;
    }
    const char *event_url = argv[1];
    const char *clip = argv[2];
    CURL *curl;
    CURLcode res;
    curl_mime *mime = NULL;
    curl_mimepart *curl_metadata_part = NULL;
    curl_mimepart *curl_file_part = NULL;
    int exit_code = 0;

    res = curl_global_init(CURL_GLOBAL_DEFAULT);
    if(res != CURLE_OK) {
        fprintf(stderr, "Errore curl_global_init(): %s\n", curl_easy_strerror(res));
        return 1;
    }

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

    mime = curl_mime_init(curl);
    if(mime == NULL){
        fprintf(stderr, "Errore curl_mime_init()\n");
        exit_code = -1;
        goto cleanup;
    }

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
    res = curl_mime_data(curl_metadata_part, metadata, CURL_ZERO_TERMINATED);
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
    res = curl_mime_filedata(curl_file_part, clip);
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
    long http_status = 0;
    res = curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &http_status);
    if(res != CURLE_OK){
        exit_code = -1;
        goto cleanup;
    }
    printf("\nHTTP status: %ld\n", http_status);
    if(http_status != 200 && http_status != 201){
        fprintf(stderr, "Consegna non confermata. HTTP: %ld\n", http_status);
        exit_code = -1;
        goto cleanup;
    }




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
    curl_global_cleanup();
    return exit_code;

}
