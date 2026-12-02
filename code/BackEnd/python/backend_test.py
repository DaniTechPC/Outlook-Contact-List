"""Backend-only diagnostics; no GUI, no Teams calls, no mailbox writes."""
import argparse
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '@ContactSyncing' / 'python'))
from app_paths import ensure_project_dirs, load_config, runtime_config
from contact_storage import load_demo
from graph_client import Graph
from phone_import import scan_phone, scan_google
from contact_sources import load_sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['init','demo','phone','google','list','microsoft'])
    parser.add_argument('--silent', action='store_true', help='Never open a sign-in browser; require cached authorization.')
    parser.add_argument('--watch', action='store_true', help='Repeat Microsoft sync using the configured interval.')
    args = parser.parse_args()
    ensure_project_dirs()
    if args.watch and args.command != 'microsoft': parser.error('--watch is for microsoft only')
    if args.command == 'init': print('Project directories and Microsoft configuration ready.'); return
    if args.command == 'demo': print(f'{len(load_demo())} demo contacts loaded from JSON.'); return
    if args.command == 'list':
        cfg, error = runtime_config()
        contacts, demo, _, _, counts, warnings = load_sources(cfg)
        if error: print("Warning:", error)
        print(f'Contact list: {len(contacts)} records (demo={demo}); {counts}')
        for warning in warnings: print('Warning:', warning)
        return
    if args.command in ('phone','google'):
        batches = scan_phone() if args.command == 'phone' else scan_google()
        for path, contacts in batches: print(f'{path.name}: {len(contacts)} contacts')
        print(f'Total {args.command} records: {sum(len(c) for _,c in batches)} (not deduplicated across files)')
        if not batches: print('Copy a .vcf export into @Contacts/' + ('Phone' if args.command=='phone' else 'GoogleContacts') + ' and retry.')
        return
    cfg = load_config()
    if not cfg.get('expected_email','').strip():
        raise ValueError('Set expected_email to the test mailbox sign-in address first.')
    graph = Graph(cfg['tenant_id'],cfg['client_id'],cfg['expected_email'],cfg.get('user_alias',''))
    interactive = not args.silent
    while True:
        try:
            contacts, _, account = graph.fetch(interactive)
            print(f'{account}: {len(contacts)} unique contacts', flush=True)
            for folder in graph.last_folders: print(f'  {folder["name"]}: {folder["count"]}', flush=True)
            print(f'Raw snapshot: {graph.last_path}', flush=True)
        except Exception as exc:
            if not args.watch or interactive:
                raise
            print(f'Sync failed; last snapshot retained: {exc}', file=sys.stderr, flush=True)
        interactive = False
        if not args.watch: break
        time.sleep(cfg.get('refresh_seconds',120))


if __name__ == '__main__':
    try: main()
    except KeyboardInterrupt: print('Stopped.')
    except Exception as exc:
        print(f'Backend test failed: {exc}', file=sys.stderr)
        sys.exit(1)
