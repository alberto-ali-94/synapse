"""NOVA: flusso di un turno vocale, dall'ascolto alla risposta."""
from __future__ import annotations

from typing import TYPE_CHECKING

from nova_core.desktop.pipeline import TurnNotice

if TYPE_CHECKING:
    from nova_core.desktop.app import NovaApp
    from nova_core.desktop.pipeline import Pipeline


def run_turn(voice_pipeline: Pipeline, desktop: NovaApp) -> TurnNotice | None:
    """Esegue un turno: ascolto, identità, memoria, risposta e riproduzione.

    Args:
        voice_pipeline: Componenti vocali e dati della conversazione: trascrittore,
            verifica della voce, memoria personale, modello GPT, sintesi vocale
            e cronologia. È creata da NovaApp e riutilizzata tra i turni.
        desktop: Applicazione desktop che gestisce finestra e worker. Riceve
            messaggi e aggiornamenti di stato; controlla lo stop richiesto
            dall'utente e il ciclo di vita dei dispositivi audio.

    Returns:
        None per continuare l'ascolto, oppure un TurnNotice per interromperlo
        e mostrare il motivo nella finestra. Stop e chiusura vengono propagati
        al worker tramite le eccezioni Cancelled e Closed.

    NovaApp._execute() chiama Pipeline.turno(), che delega a questa funzione.
    """
    # 1. Microfono → testo e verifica vocale in parallelo.
    text, identity = voice_pipeline._listen_and_transcribe(desktop)
    if not text:
        return TurnNotice(voice_pipeline.config.text("Non ho rilevato parole.", "No speech detected."))

    # 2. Ogni domanda riceve risposta anche se la voce è incerta.
    voice_pipeline._apply_voice_identity(desktop, identity)
    desktop._message("user", text)

    # 3. Testo + identità → memoria e contesto, oppure una risposta già disponibile.
    reply = voice_pipeline._prepare_reply(desktop, text)
    if reply is not None:
        return voice_pipeline._play_texts(desktop, [reply])

    # 4. Contesto + domanda → richiesta al modello.
    request = voice_pipeline._prepare_request(desktop, text)
    if voice_pipeline.config.gpt_stream and hasattr(voice_pipeline.llm, "stream_chat"):
        # Le frasi passano alla voce mentre arrivano; la risposta completa
        # viene validata e salvata prima di concludere la riproduzione.
        return voice_pipeline._gpt_stream_turn(desktop, request)

    # 5. Risposta completa → cronologia e memoria → sintesi e altoparlanti.
    response = voice_pipeline._generate_reply(desktop, request)
    reply = voice_pipeline._accept_reply(desktop, request, response)
    notice = voice_pipeline._play_texts(desktop, [reply])
    return voice_pipeline._finish_playback(desktop, notice)


def main(argv=None):
    from nova_core.desktop.app import main as open_window, parse_config
    from nova_core.desktop.macos import launch_in_app_bundle

    parse_config(argv)
    launch_in_app_bundle(__file__)
    open_window(argv)


if __name__ == "__main__":
    main()
