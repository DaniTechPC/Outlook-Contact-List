OUTLOOK CONTACT LIST — v0.3 BACKEND INTEGRATION

UPDATE FROM v0.2
  Close the existing EXE using Exit (closing its window only hides it).
  Stop any backend watcher with Ctrl+C. Extract this PATCH over the project root.
  It does not include or overwrite microsoft_sync.json or any private contacts.
  Run build\Build.bat to install msal-extensions and rebuild the EXE.
  The only batch file remains the builder; no new launcher is required.

MICROSOFT AUTHENTICATION
  Existing Entra registration and Contacts.Read delegated permission are unchanged.
  Set tenant_id, client_id, expected_email (sign-in UPN) and refresh_seconds in
  configuration\microsoft_sync.json. Close and reopen the EXE after changing it.
  Sign in once on Windows, using Connect Microsoft 365 or the CLI microsoft command.
  Microsoft Authentication Extensions stores an encrypted token cache using
  Windows DPAPI under %LOCALAPPDATA%\RandallContacts\Authentication. The cache
  is specific to the current Windows user, app, tenant and expected mailbox.
  Subsequent runs attempt silent authentication, including refresh-token renewal.
  No plaintext token fallback is used. Non-Windows testing uses memory only.
  Microsoft can require reauthentication (MFA, policy changes, token revocation,
  password changes, etc.). If that happens, click Connect Microsoft 365 manually.
  Automatic GUI refreshes never open a sign-in window.
  To remove cached authorization locally, close the app/watcher and delete the
  Authentication directory; this removes local caches, not server consent.

CONTACTS
  @Contacts\Microsoft\<account-key>\contacts.json  Raw Graph snapshot.
  @Contacts\Phone\*.vcf                            Phone exports.
  @Contacts\GoogleContacts\*.vcf                   Google exports (vCard).
  @Contacts\Demo\contacts.json                     Fictional demo records.
  All private data is gitignored; empty folder markers may be tracked.
  Microsoft snapshots now store tenant and profile metadata. Old v0.2 snapshots
  are intentionally not loaded into the GUI until one successful v0.3 sync
  verifies the account and upgrades the snapshot.
  The EXE loads verified snapshots and local VCF files on startup and refresh.
  When configured or using real imports, demo records are not mixed in.
  Phone and Google records are displayed with Microsoft contacts, including
  favorites and click-to-call. Refresh or reopen to pick up changed VCF files.
  Source records are not merged by name or number. Export files remain intact.
  Imported Google and phone contacts are read-only; no uploads to Outlook.
  VCF parser supports common UTF-8 vCard 3.0/4.0, not all legacy formats.
  Automatic Google People API and iCloud synchronization are not implemented.
  Raw contacts and favorites are still plaintext locally. Protect the Windows
  profile and project directory. Git ignore does not untrack previously tracked
  private data or remove it from repository history.

BACKEND TESTS (CMD, project root, after build)
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_selftest.py
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_test.py microsoft
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_test.py microsoft --silent
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_test.py microsoft --watch --silent
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_test.py phone
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_test.py google
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_test.py list
  Stop watcher before running the EXE's own live sync (avoid competing snapshot
  writers). --silent never launches a sign-in window. Failed Graph syncs leave
  the last complete snapshot intact. The GUI uses configured refresh_seconds.
  Full snapshot refresh, not push notifications or delta sync.
  Microsoft operations remain read-only; Teams calling is unchanged.

TESTING
  Offline mocked token acquisition, Graph pagination, failure recovery, account
  guard, source aggregation, VCF parsing, and Linux virtual-display GUI smoke
  tests passed. Windows EXE build, DPAPI persistence, live login and Teams calls
  need testing on Windows. No live Microsoft or Google accounts were accessed.

V0.4 — CONTACTS MANAGER AND QUICK DIAL
-------------------------------------
Apply the changed-files patch over v0.3. Do not replace your configuration
or any @Contacts data. Exit the previous EXE completely using Exit (v0.3)
or More Options > Exit Program (v0.4), then run build\Build.bat.
The builder adds an application icon and stages the EXE in AllDependencies
before replacing the project-root EXE. The Windows build must be tested locally.

In your existing configuration\microsoft_sync.json add a user_alias property:
    "user_alias": "Jim Randall - Office",
Keep the existing IDs, expected_email, and refresh_seconds. The alias appears
in the manager banner. On the next complete Microsoft sync, the snapshot is
written to @Contacts\Microsoft\Jim Randall - Office\contacts.json. Verified
older application snapshots for this same account are retired only after the
new snapshot is safely written. Reserved/invalid Windows filename characters
are sanitized; overly long folder names are shortened; if an unrelated account
already uses the alias, the folder name gets an identity suffix. The visible
banner still uses the full alias. A blank alias retains the identity-based path.

The main X minimizes the manager and preserves its taskbar entry and dock.
The dock minus button hides it; restoring the manager's taskbar entry restores
only the dock if the main manager was minimized before hiding. Open Contacts
Manager explicitly restores the one main window. Use More Options > Exit
Program for a complete exit. When the main window is minimized, its taskbar
Close window command is intended to exit; Windows taskbar event behavior needs
verification on a real Windows desktop. Normal taskbar activation/minimize
behavior still applies if the manager is already open.

Search both interfaces by name, company or phone digits. Quick Dial shows
favorites by default and up to 150 matching contacts when searching. The plus
button adds a favorite. Add tabs with the group plus button; right-click a
contact to add to groups, remove from a group, edit or delete. Duplicate checks
use the same ID or matching name plus phone/email. Group removals ask for
confirmation. Favorites and groups persist per configured profile in
%LOCALAPPDATA%\RandallContacts\contact_preferences.json. Existing favorites
are imported from favorites.json when a profile is first loaded.

IMPORTANT: Edit Contact and Delete User are local-only in this version.
Edits are saved as local overrides; Delete User excludes the contact from the
manager and all groups across future refreshes. It does NOT delete the Outlook
contact or change imported VCF files. More Options > Restore removed contacts
restores excluded records (not group memberships). Microsoft Graph continues
using Contacts.Read. No new Graph consent is required for this update.
Contact preferences and raw data are locally readable plaintext; no new
contact files are shipped in this patch.

Offline tests:
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\backend_selftest.py
  build\AllDependencies\venv\Scripts\python.exe code\BackEnd\python\ui_selftest.py
The GUI tests open temporary demo windows on an interactive desktop, not the
live account, and do not place calls. Native Windows taskbar activation and
Windows EXE compilation are not validated by the Linux test environment.
