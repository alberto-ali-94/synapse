"""Segnala gli eventi di movimento della camera ONVIF."""

import argparse
import re
import sys
from time import monotonic, sleep
from urllib.parse import quote, quote_plus

from onvif import ONVIFClient, ONVIFOperationException, ONVIFParser


TT = "{http://www.onvif.org/ver10/schema}"
TOPIC = ".//{http://docs.oasis-open.org/wsn/b-2}Topic"
MOTION_FIELDS = {"ismotion", "motion", "ishuman", "humandetected"}


def pull_motion(pullpoint, parser):
    """Legge un gruppo di notifiche ONVIF e rileva uno stato di movimento attivo."""
    response = pullpoint.PullMessages(Timeout="PT5S", MessageLimit=10)
    notifications = getattr(response, "NotificationMessage", None) or []
    topics = parser.get_extracted_texts("topic", len(notifications)) if notifications else []
    for index, notification in enumerate(notifications):
        elements = getattr(notification.Message, "_value_1", None)
        if not elements:
            continue
        message = elements[0] if isinstance(elements, list) else elements
        topic = (topics[index] or "") if index < len(topics) else ""
        operation = message.get("PropertyOperation") or ""
        fields = {
            (item.get("Name") or "").lower(): (item.get("Value") or "").lower()
            for item in message.findall(f"{TT}Data/{TT}SimpleItem")
        }
        if operation.lower() in {"initialized", "deleted"}:
            continue
        motion_topic = any(word in topic.lower() for word in ("motion", "human", "peopledetect"))
        for name, value in fields.items():
            is_motion_state = name in MOTION_FIELDS or (motion_topic and name == "state")
            if is_motion_state and value in {"true", "1"}:
                return True
    return False


def wait_for_motion(pullpoint, parser):
    """Attende il primo evento di movimento durante la prova di due minuti."""
    deadline = monotonic() + 120
    while monotonic() < deadline:
        if pull_motion(pullpoint, parser):
            return True
    return False


def listen_for_motion(pullpoint, subscription, parser):
    """Rinnova la sottoscrizione e scrive MOTION per ogni gruppo di eventi rilevante."""
    renew_at = monotonic() + 90
    while True:
        if monotonic() >= renew_at:
            subscription.Renew(TerminationTime="PT3M")
            renew_at = monotonic() + 90
        if pull_motion(pullpoint, parser):
            print("MOTION", flush=True)


def onvif_error(error, username, password):
    """Riassume un errore ONVIF omettendo URL e credenziali."""
    detail = re.sub(r"(?i)\b(?:https?|rtsps?)://[^\s<>\"']+", "[URL]", str(error))
    for secret in filter(None, (username, password)):
        variants = {secret, quote(secret, safe=""), quote_plus(secret)}
        for variant in sorted(variants, key=len, reverse=True):
            pattern = rf"(?<!\w){re.escape(variant)}(?!\w)" if secret == username else re.escape(variant)
            detail = re.sub(pattern, "[omesso]", detail)
    return " ".join(detail.split())[:400]


def main():
    """Apre la sottoscrizione ONVIF e avvia la prova singola o l’ascolto continuo."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--continuous', action='store_true', help='Resta in ascolto e rinnova la sottoscrizione')
    parser.add_argument('host', type=str, help='ONVIF IP')
    parser.add_argument('port', type=str, help='ONVIF port')
    parser.add_argument('uname', type=str, help='User name ONVIF')
    parser.add_argument('psw', type=str, help='Password ONVIF')
    args = parser.parse_args()

    host = args.host.strip()
    port = int(args.port.strip())
    username = args.uname.strip()
    password = args.psw.strip()

    parser = ONVIFParser(extract_xpaths={"topic": TOPIC})
    client = ONVIFClient(host, port, username, password, timeout=20, plugins=[parser])
    if args.continuous:
        print("Listener ONVIF in ascolto continuo.", file=sys.stderr, flush=True)

    while True:
        subscription = None
        try:
            reference = client.events().CreatePullPointSubscription(InitialTerminationTime="PT3M")
            subscription = client.subscription(reference)
            pullpoint = client.pullpoint(reference)
            if args.continuous:
                listen_for_motion(pullpoint, subscription, parser)

            print(
                "In ascolto per due minuti. Parti fuori inquadratura e poi passa davanti alla camera.",
                file=sys.stderr,
                flush=True,
            )
            if not wait_for_motion(pullpoint, parser):
                print("Nessun evento di movimento riconosciuto durante la prova.", file=sys.stderr)
                return 1
            print("MOTION", flush=True)
            return 0
        except ONVIFOperationException as error:
            print(f"Errore ONVIF: {onvif_error(error, username, password)}", file=sys.stderr)
            if not args.continuous:
                return 1
        finally:
            if subscription is not None:
                try:
                    subscription.Unsubscribe()
                except ONVIFOperationException:
                    print("Chiusura della sottoscrizione non confermata. Scadrà da sola.", file=sys.stderr)

        sleep(2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as error:
        print(f"Prova interrotta ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
