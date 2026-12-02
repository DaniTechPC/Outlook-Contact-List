"""Backend-only diagnostics; no GUI, no Teams calls, no mailbox writes."""
import argparse
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '@ContactSyncing' / 'python'))
from app_paths import ensure_project_dirs, load_config
from contact_storage import load_demo
from graph_client import Graph
from phone_import import scan_phone


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['init','demo','phone','microsoft'])
    parser.add_argument('--watch', action='store_true', help='Repeat Microsoft sync using the configured interval.')
    args = parser.parse_args()
    ensure_project_dirs()
    if args.watch and args.command != 'microsoft': parser.error('--watch is for microsoft only')
    if args.command == 'init': print('Project directories and Microsoft configuration ready.'); return
    if args.command == 'demo': print(f'{len(load_demo())} demo contacts loaded from JSON.'); return
    if args.command == 'phone':
        batches = scan_phone()
        for path, contacts in batches: print(f'{path.name}: {len(contacts)} contacts')
        print(f'Total phone records: {sum(len(c) for _,c in batches)} (not deduplicated across files)')
        if not batches: print('Copy a .vcf export into @Contacts/Phone and retry.')
        return
    cfg = load_config()
    if not cfg.get('expected_email','').strip():
        raise ValueError('Set expected_email to the test mailbox sign-in address first.')
    graph = Graph(cfg['tenant_id'],cfg['client_id'],cfg['expected_email'])
    interactive = True
    while True:
        contacts, _, account = graph.fetch(interactive)
        interactive = False
        print(f'{account}: {len(contacts)} unique contacts', flush=True)
        for folder in graph.last_folders: print(f'  {folder["name"]}: {folder["count"]}', flush=True)
        print(f'Raw snapshot: {graph.last_path}', flush=True)
        if not args.watch: break
        time.sleep(cfg.get('refresh_seconds',120))


if __name__ == '__main__':
    try: main()
    except KeyboardInterrupt: print('Stopped.')
    except Exception as exc:
        print(f'Backend test failed: {exc}', file=sys.stderr)
        sys.exit(1)
