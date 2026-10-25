from django.core.management.base import BaseCommand

from shop.sample_data import load_sample_data


class Command(BaseCommand):
    help = "Load invented sample filters so search, cart, and checkout can be tried."

    def handle(self, *args, **options):
        load_sample_data()
        self.stdout.write("Sample filters are loaded. Search for SB-1001.")
