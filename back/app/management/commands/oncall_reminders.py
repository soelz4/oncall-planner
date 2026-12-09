from django.core.management.base import BaseCommand, CommandError

from app.notif.service import main
from app.notif.worker import run_worker


class Command(BaseCommand):
    help = 'Run private Mattermost reminders, or the periodic worker.'
    requires_system_checks = []

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--loop', action='store_true')
        mode.add_argument('--send', action='store_true')
        mode.add_argument('--dry-run', action='store_true')
        parser.add_argument('--now')

    def handle(self, *args, **options):
        if options['loop']:
            if options['now']:
                raise CommandError('--now is only available with --dry-run')
            code = run_worker()
        else:
            argv = ['--send' if options['send'] else '--dry-run']
            if options['now']:
                argv += ['--now', options['now']]
            code = main(argv)
        if code:
            raise CommandError('Reminder check failed; see the preceding structured logs.')
