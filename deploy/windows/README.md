# Clipper on a Windows PC

Free: no account, card or hosting. The PC has to stay on and signed in.

## Install
1. Download the project as a ZIP, right-click it and choose **Extract All**. Keep the folder; Clipper runs from it.
2. Open the folder and double-click **Start Clipper.bat**. If Windows shows "Windows protected your PC", choose **More info**, **Run anyway**: the file is not signed.
3. The first start downloads about 2 GB. Then choose a password, which is what your phone signs in with, and say whether Clipper should start with Windows.
4. The dashboard opens in the browser. Keep the black window open; closing it stops Clipper.

## Phone
* **At home:** open the "On your phone" address from the black window. If Windows asks about network access, allow **private networks** only. If the page does not open, check that the PC's Wi-Fi is set to "Private network".
* **Elsewhere, and as a home-screen app:** install Tailscale (free for personal use) on the PC and the phone, with the same account. Then run `tailscale serve --bg 8420` once on the PC and approve HTTPS on the page it links to. It prints a private `https://` address that only your own devices can open.
* Never forward port 8420 on your router.

## Good to know
* Clipper stops the PC from falling asleep by itself. The Sleep button, closing a laptop's lid and Windows updates still interrupt it. Unfinished jobs continue at the next start.
* Videos, clips and settings are in `C:\Users\<you>\Clipper`, programs in `%LOCALAPPDATA%\Clipper`. Delete both, and `Clipper` from the Startup folder (`shell:startup`), to remove everything.
* New password or other start-up choice: delete `%LOCALAPPDATA%\Clipper\asked.txt` and start again.
* Update: download the new ZIP and start it. Your data stays.
