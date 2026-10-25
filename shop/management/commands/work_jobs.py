from django.core.management.base import BaseCommand

from shop.services.inventory import release_expired_holds
from shop.services.jobs import run_due_jobs


class Command(BaseCommand):
    help = "Send queued email and release unpaid stock holds that have expired."

    def handle(self, *args, **options):
        released = release_expired_holds()
        finished = run_due_jobs()
        self.stdout.write(f"Released {released} hold(s). Finished {finished} job(s).")
