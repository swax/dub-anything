"""Find rental offers, transfer files and bring completed jobs home."""

from dubbing.cli import dispatch

COMMANDS = {
    "offers": ("cloud.cloud_offers", "Find rental offers and check host locations."),
    "transfer": ("cloud.transfer", "Send or retrieve a file with resumable transfers."),
    "archive": ("cloud.job_archive", "Pack or install a verified job archive."),
}

if __name__ == "__main__":
    raise SystemExit(dispatch(__doc__, COMMANDS))
