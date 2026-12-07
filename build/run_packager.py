"""Watch PyInstaller progress; retry a stalled build once, with clean analysis."""
import os
from pathlib import Path
import subprocess
import sys
import time

STALLED = 124


def stop_tree(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        import signal
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=15)


def run_logged(command, log, stall=180, maximum=1200, heartbeat=20, interval=0.25):
    print(f'Build log: {log}', flush=True)
    env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
    with log.open('wb') as output, log.open('rb') as reader:
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, env=env,
                                   start_new_session=os.name != 'nt')
        start = last_output = last_heartbeat = time.monotonic()
        def drain():
            data = reader.read()
            if data:
                sys.stdout.write(data.decode('utf-8', errors='replace'))
                sys.stdout.flush()
            return bool(data)
        try:
            while True:
                now = time.monotonic()
                if drain():
                    last_output = now
                result = process.poll()
                if result is not None:
                    drain()
                    return result
                if now - last_output >= stall or now - start >= maximum:
                    print('\nPyInstaller exceeded the build timeout; stopping its process tree.', flush=True)
                    stop_tree(process)
                    drain()
                    return STALLED
                if now - last_heartbeat >= heartbeat:
                    print(f'[Build watchdog] {int(now-start)}s elapsed; '
                          f'{int(now-last_output)}s since last PyInstaller output.', flush=True)
                    last_heartbeat = now
                time.sleep(interval)
        except BaseException:
            stop_tree(process)
            raise


def main():
    build = Path(__file__).resolve().parent
    root = build.parent
    deps = build / 'AllDependencies'
    target = deps / 'dist' / 'Outlook Contact List.exe'
    target.unlink(missing_ok=True)
    command = [sys.executable, '-X', 'faulthandler', '-m', 'PyInstaller',
               '--noconfirm', '--onefile', '--windowed', '--noupx',
               '--name', 'Outlook Contact List', '--icon',
               str(root/'code/FrontEnd/python/contacts.ico'),
               '--distpath', str(deps/'dist'), '--workpath', str(deps/'pyinstaller-work'),
               '--specpath', str(deps/'spec')]
    for folder in ('BackEnd', 'FrontEnd', '@ContactSyncing', '@CallForwarding'):
        command.extend(['--paths', str(root/'code'/folder/'python')])
    entry = str(root/'code/BackEnd/python/main.py')
    repair = '--repair' in sys.argv[1:]
    print('Python:', sys.executable, sys.version.split()[0], flush=True)
    for attempt in (1, 2):
        clean = repair or attempt == 2
        flags = ['--clean', '--log-level', 'DEBUG'] if clean else ['--log-level', 'INFO']
        log = deps / ('pyinstaller-retry.log' if attempt == 2 else 'pyinstaller-build.log')
        result = run_logged([*command, *flags, entry], log)
        if result == 0 and target.is_file():
            return 0
        if result != STALLED or attempt == 2:
            print('Packaging did not complete. Review the log above. '
                  'Run build\\Build.bat repair to recreate the local build environment.', flush=True)
            return result or 1
        target.unlink(missing_ok=True)
        print('Retrying once with a clean PyInstaller analysis and DEBUG logging.', flush=True)
    return 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\nBuild cancelled. The previous root executable is unchanged.', flush=True)
        sys.exit(130)
