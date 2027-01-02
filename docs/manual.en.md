# Lab Data Catalog: manual

For the person who manages this app in a lab (the administrator). No programming knowledge is needed. The Japanese version is [manual.md](manual.md).

**What the app does**: it registers listings of the files on unplugged HDDs, so you can search for who has a file and on which HDD. It does not read file contents and writes nothing to the HDDs.

| To do this | Read |
| --- | --- |
| Start using the app | 1 |
| Register, find or lend an HDD | 2 |
| Let other computers search | 3 |
| Prepare for a computer failure, or move to another computer | 4 |
| Handle graduation, transfers or a change of owner | 5 |
| Update the app | 6 |
| Solve a problem | 7 |

## 1 Installation

You need Windows 11 (64-bit) and Microsoft Edge. An internet connection is not needed.

1. Open the installer, `labdata-setup-(version).exe`, and follow the steps. Administrator rights are not needed. The installer is not signed yet, so Windows shows a warning. Before continuing, compare the file with `SHA256SUMS.txt` on the download page, or ask the person who gave it to you.
2. Open "Lab Data Catalog" from the Start menu.
3. In "First-time setup", choose the administrator's login name, display name and password (at least 10 characters). Setup is complete when the search page appears.

**Language**: the app follows the language of Windows. To change it, use the "日本語" or "English" button at the top right. Each person's choice is remembered in their browser.

Data is stored in `C:\Users\（利用者名）\AppData\Local\labdata`, where （利用者名） is your Windows user name. It stays there when you remove or reinstall the app.

**To remove the app**: stop sharing and close the app. In Windows, open Settings → Apps → Installed apps, and choose Uninstall from the "…" menu of Lab Data Catalog. Delete the data folder above yourself only if you no longer need the data.

**On a Mac (trial version)**: you need a Mac with Apple silicon, and Google Chrome or Microsoft Edge. It has not been tested on a real person's Mac or with external HDDs.

1. Open `labdata-(version)-arm64.dmg`, move "Lab Data Catalog" to "Applications", and open it.
2. When a warning appears, close it without moving the app to the Trash. In System Settings → Privacy & Security, press "Open Anyway", then open the app again.
3. To quit, click the app's icon in the Dock and press "Quit" in the small window.

Data is stored in `~/Library/Application Support/labdata`. To remove the app, quit it and move it from Applications to the Trash. Your data stays.

- **Where to keep the computer**: keep the management computer in a locked room. We recommend turning on Windows encryption (BitLocker).
- **Who can use it**: anyone signed in as the same Windows user can open the data files directly. Set up a Windows user that only the administrator uses.

## 2 Everyday use

### Register an HDD (management computer only)

1. Press "Register HDD", enter a name and storage place, and save. If the HDD belongs to someone else, choose that person as the owner.
2. Put the large ID (starting with `LAB-`) on the outside of the HDD.
3. Connect the HDD and press "Register a folder listing". Enter the last 4 characters of the ID on the label, then choose the HDD or a folder.
4. Check the counts and examples. If everyone may see them, press "Send listing".

If an HDD holds only copies of other HDDs, set its type to "Backup". Its files are then left out of normal results, and only their number is shown.

When the contents change, press "Rescan" on the HDD's page. If you choose the wrong HDD, a warning appears and the update stops. If you updated by mistake, "Go back to the previous listing" returns to the one before.

### Search

Enter part of a file or folder name. Words separated by spaces must all match.

### Browse folders

If you do not know what to search for, open "Browse folders" and choose an HDD on the left. You can go through the folders as they were when the HDD was registered, without connecting it.

- Press a folder name to open it, and "Up" to go back. On the keyboard, use ↑ and ↓ to move, Enter to open and Backspace to go up.
- Empty folders are not shown, and the files themselves cannot be opened.

### Lend, return, report missing

Use "Current location" on the HDD's page. Anyone can record borrowing an HDD, returning what they borrowed, or that an HDD is missing. Only the owner and administrators can lend to someone else, or mark an HDD as found, broken or retired.

### Add users

On the "Users" page, fill in the login name and display name under "Invite". Give the temporary password to the person directly. They choose their own at first login.

## 3 Sharing (searching from other computers)

The management computer accepts connections, and other people open the app in a browser (tested with Microsoft Edge and Firefox). HDDs cannot be read or registered that way.

**Before you start**, check your institution's network rules and whether the registered information may be seen on the network.

### 3.1 Prepare a name, address and certificate

Sharing needs a certificate: a file that proves the connection goes to the right computer, and that lets it be encrypted.

| Method | When it fits | Setup on each computer |
| --- | --- | --- |
| **A. Certificate from your institution (recommended)** | The IT department can issue one for an internal name | Probably none |
| B. Certificate made in the lab | A is not possible | Once on each computer |

**Method A**

1. Ask the IT department for a fixed address for the management computer, a name usable on the internal network, and a server certificate for that name.
2. Get the certificate and private key in PEM format without a passphrase. If there is an intermediate certificate, append it to the certificate file.
3. Do not leave the private key anywhere except the management computer.

**Method B**

1. Ask someone experienced with certificates to make a certificate authority for the lab and a certificate for the management computer's name. Keep the authority's private key on offline media, locked away.
2. On each user's computer, add the authority's certificate (not its private key) to "Trusted Root Certification Authorities". That computer then trusts every certificate the authority issues, so the private key must be well protected. Check your IT department's rules first.
3. Remove it from each computer when it is no longer needed.

In both cases, **do not ignore browser warnings.** A warning means that the setup is not finished.

### 3.2 Start sharing

1. Open "Sharing". Enter the name on the certificate, this computer's address, the port (normally 8443) and the allowed addresses (lab or campus), and save.
2. Choose and install the certificate and private key.
3. Have the IT department or the computer's manager set Windows Firewall to accept connections to this port only from the allowed addresses. Do not make it reachable from the internet, for example by port forwarding.
4. Press "Start sharing" and give the URL to the people who will use it.

Sharing continues after you close the window. **It stops when the computer restarts, signs out or sleeps**, and must then be started again. Turn off sleep while sharing.

### 3.3 Certificate expiry

Administrators see a notice from 30 days before expiry. Get a new certificate, stop sharing, and replace it.

## 4 Backup and restore

### 4.1 Setup (once)

1. Prepare a USB drive or similar and create a folder on it (for example `E:\labdata-backup`). **Do not use an HDD that holds research data.**
2. On the "Backup" page, set that folder as the backup location.
3. Press "Make a recovery key". Write the key (starting with `AGE-SECRET-KEY-1`) on paper, then type it in from your copy to confirm. **You cannot see it again after leaving the page.**
4. Keep the key in a locked place, away from the backup media. If both are stolen together, the contents can be read. Without the key, you cannot restore on another computer.

### 4.2 Every day

While the app or sharing is running, a backup is made once a day. A notice appears if none has succeeded for 3 days. Once a week, check "Last success" on the "Backup" page, and keep one of the media unplugged somewhere else.

The backup contains the HDD records and file listings. **It does not contain the research data on the HDDs.** Back that up separately.

### 4.3 Restore on another computer

1. Install the app on the new computer as in section 1. Under "First-time setup", choose to restore from a backup file.
2. Choose the backup file (`.labcat`), enter the recovery key, and press "Load and check".
3. Check the backup date and counts, and press "Switch to this catalog". Close the window and open the app again.
4. Choose an administrator and set a password.
5. On the "Users" page, issue temporary passwords to current members only. Deactivate people who have left.
6. Set the backup location again. If you use sharing, start again from section 3.

If you restore on the computer you already use, the earlier data is kept.

## 5 Change of owner, graduation and transfers

1. On the "Users" page, press "Handover" for the person. You see the HDDs they own and hold.
2. Compare the list with the actual HDDs. Have borrowed ones returned, and record the return.
3. For HDDs that stay in the lab, choose the new owner. The ID does not change, so the label stays.
4. For HDDs that leave the lab, press "Retire" under "Broken or retired" on the HDD's page.
5. Ask the new owner to try searching, and rescanning on the management computer.
6. Deactivate the person on the "Users" page. Their access ends at once.

**When the administrator changes**, invite the new one first and confirm that they can log in before deactivating the old one. Make a new recovery key and a new backup, then dispose of the old backup files.

## 6 Updating

1. On the "Backup" page, press "Back up now" and check that it succeeded.
2. Stop sharing and close the app.
3. Open the new installer. Your data is not touched.
4. Open the app. If the data format changes, a copy from before the change is kept in `before-update` in the data folder.
5. Check that the number of HDDs and a few search results are the same as before, then start sharing.

If something goes wrong, contact the developer before going back to an old version. What you entered in the new version could be lost.

## 7 Troubleshooting

| What happened | What to do |
| --- | --- |
| "The app is already open" | Look for the open window. If there is none, restart the computer |
| Forgotten password | An administrator issues a temporary password on the "Users" page |
| Locked for 15 minutes | This happens after 5 wrong passwords in a row. Wait 15 minutes |
| "Unreadable places" appear | You lack permission, or the HDD has a fault. You can still register; those places keep their earlier details |
| Reading stops partway | Reconnect the HDD and try again. The previous listing is still there |
| The sharing URL does not open | Check the "Sharing" page on the management computer. Start again after a restart or sleep |
| Someone unknown may have used it | Press "Stop sharing", check "History", and contact the person in charge and your information security office |
