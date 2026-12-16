# iPhone version of the health app (2026-11-15)

## What it is
A home-screen web app for iPhone (it also works on Android). It opens like a normal
app and works with no signal. Everything you enter stays on the phone until you send it.

On the phone you can:
- Log meals by searching the same 8,789 USDA foods as the desktop, or your own foods
  from the PC. Portions use household sizes (1 large egg, 1 slice), with calories shown.
  You can also type a food that isn't listed, with optional calories.
- Log water (+250 / +500 mL buttons, or another amount), symptoms (0 to 10), medications
  (tap your PC medications after "Load from PC"), readings (weight, blood pressure,
  pulse, blood sugar, temperature, oxygen), activity and sleep.
- Edit or delete any entry by tapping it. A delete can be undone for a few seconds.
- Move between days, and see the day's calories and water.

## How data gets to the PC
1. Phone: Send to PC, then save the file to iCloud Drive or OneDrive, or email it to yourself.
2. PC: Phone (new item in the menu) > Choose the file from the phone > type the passphrase.
3. You see every entry first (new, changed on phone, deleted on phone, already here,
   or cannot be imported and why). Untick anything you don't want, then press Import.

You can send the same file again safely: entries already on the PC are skipped. If you
edited an entry on the phone, the PC replaces its copy. If you deleted it on the phone,
the PC removes it (kept in the audit trail).
A medication must exist on the PC with the same name. If it doesn't, the preview says so
instead of guessing.

PC to phone: Phone > Make a file for the phone. This saves your current medications,
your own foods and recent foods. On the phone, open Send to PC > Load from PC.

Both files are locked with your passphrase (AES-256-GCM, key from PBKDF2-SHA256 with
600,000 rounds). The desktop app still never opens a network connection.

## Putting it on your iPhone
The phone app has to be served from an https web address once, so Safari can install it.
The free option is GitHub Pages (the code is public, but your data never goes there):
1. Create a free GitHub account and a new public repository, for example "lor-health-phone".
2. Upload everything inside personal_health/mobile/ (or unzip lor-health-phone-app.zip and
   upload its contents). Then go to Settings > Pages, choose branch "main", and Save.
3. On the iPhone, open https://YOUR-NAME.github.io/lor-health-phone/ in Safari.
4. Tap Share > Add to Home Screen. Open it from the Home Screen.
5. Go to Send to PC and set a passphrase.
(If GitHub is connected to Claude, Claude can do steps 1 and 2 for you.)

## Desktop changes (in personal_health_mobile.zip)
New: health/services/phone_sync.py, health/ui/phone.py, mobile/ (the phone app),
scripts/build_mobile_foods.py, tests/test_phone_sync.py, tests/data/phone_export_sample.lhp.
Small edits: ui/shell.py (Phone in the menu), ui/app.py (open_phone, screen wiring),
cli.py (phone-import and phone-setup commands).
No database migration was needed.

Tests: full suite passes (11 new phone tests, including a real file made by the
phone app in a browser), and scripts/review_gate.py passes with 0 warnings.
The phone app was tested in Chromium with iPhone 13 emulation (light and dark, offline
reload, no outside network requests). It has not been tried on a real iPhone yet.

## Merging
This is built on personal_health_usability.zip (Update 2). It does not include this
morning's PC-only changes (voice typing, meal sentences) or the edit/delete work from the
other thread. The new files copy straight across; the three small edits are easy to merge.
