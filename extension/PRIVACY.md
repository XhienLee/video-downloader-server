# Privacy policy: Stashd Sender

Stashd Sender sends web page addresses to **a Stashd server that you run and enter yourself**. It has no server of its own.

## What the extension does with your data
- **Page addresses.** When you press Send, use the right-click menu, or choose "Send all tabs", the address (and, for the tab list, the page title shown in the confirmation) is sent to the server address you configured. Nothing is sent otherwise.
- **Settings.** Your server address and preferences (type, quality, extras, notifications) are stored with `storage.local` on this device only. They are not synced to your browser account. The password is kept in memory (`storage.session`) and forgotten when the browser closes, unless you turn on "Remember the password on this device" in the settings. Then it is saved unencrypted in `storage.local` on disk.
- **Server replies.** The queue, thumbnails and channel video lists come from your server and are shown in the popup. They are not stored by the extension beyond the open popup, except for a small record of job states used to detect when a download has finished.

## What it does not do
- No analytics, advertising, tracking or crash reporting.
- No data is sent to the developer or to any third party.
- No remote code. All scripts and the font are bundled in the package.
- It does not read page content. It reads only the address of the tab you act on, and the addresses and titles of open tabs when you choose "Send all tabs".

## Permissions, and why
| Permission | Why |
|---|---|
| `activeTab` | Read the address and title of the page when you open the popup. |
| `storage` | Save your settings on this device. |
| `contextMenus` | The right-click "Send to Stashd" items. |
| `alarms` | Check progress every 30 seconds while a download is running, for the toolbar badge and finish notifications. |
| `downloads` | The "Save file" and "Save ZIP" buttons copy a finished file from your server to your computer. |
| Server address (optional host permission) | You approve one server, your own, when you save settings. Browsers cannot limit this to a single port, so the permission covers every port on that one host. Nothing else can be reached, and the extension only ever contacts the address you entered. |
| `tabs` (optional) | Requested only when you press "Send all tabs", to list the tabs in the current window. |
| `notifications` (optional) | Requested only when you switch finish notifications on. |

## Your server
Whoever runs your Stashd server sees the addresses you send. If the server uses plain HTTP over a network you do not control, the password and addresses travel unencrypted. Use HTTPS or a VPN for non-local servers. The settings page warns about this.
