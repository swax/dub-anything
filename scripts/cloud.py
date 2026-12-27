"""Find rental offers, direct a job on a rented box and bring it home."""

from dubbing.cli import dispatch

COMMANDS = {
    "offers": ("cloud.cloud_offers", "Find rental offers and check host locations."),
    "rent": ("cloud.rent", "Rent an offer for a job, try the box out and start its setup."),
    "transfer": ("cloud.transfer", "Send or retrieve a file with resumable transfers."),
    "sync": ("cloud.sync", "Send a job's changed rows to a box and check them there."),
    "on": ("cloud.remote", "Run one of the repo's scripts on a box."),
    "archive": ("cloud.job_archive", "Pack or install a verified job archive."),
    "home": ("cloud.home", "Bring a finished dub and its job home, checked."),
    "box": ("cloud.box", "Show a job's rented box, or destroy it once the job is home."),
}

if __name__ == "__main__":
    raise SystemExit(dispatch(__doc__, COMMANDS))
