# Branding

What is branded now, and how to brand the rest. Everything on the ERPNext side is **settings only**: no code change is needed.

## 1. What is branded now

| Place | State |
|---|---|
| Station login screen (Raspberry Pi) | The Onebook logo is shown. This lives in the station repository `OneBook-ERP/packstation-pi`, not in this app. |
| This app's own look in ERPNext | No custom logo, CSS or JavaScript is shipped. `public/` is empty apart from a placeholder, and the logo hooks in `hooks.py` are commented out. |
| App name and title | App title "Pack Station", publisher "Harris2609" (`hooks.py`). |
| Workspace **Packing** and the Pack Station rail and desktop entries | All use the stock Frappe icon named `package`. |
| ERPNext-wide branding (site logo, favicon, splash, navbar logo, letter head) | **Planned, not done.** |

## 2. Where ERPNext branding is set

Field names below were looked up in the installed Frappe source (`apps/frappe`, Frappe 16.50 on the development bench). **They are to be confirmed on the live Onebook site**, because a hosted site may run another version or hide some of these settings.

| What | Where in the desk | Field (as found in the Frappe source) |
|---|---|---|
| Logo of the desk and login | **Website Settings** > Brand | `app_logo` (label "App Logo") |
| Brand image on the website | **Website Settings** > Brand | `banner_image` (label "Brand Image"), `brand_html` |
| Browser tab icon | **Website Settings** | `favicon` (label "FavIcon"; the field help says an `.ico` file, 16 x 16 px) |
| Splash image | **Website Settings** | `splash_image` (label "Splash Image") |
| Footer logo | **Website Settings** | `footer_logo` |
| Application name on the login page | **System Settings** | `app_name` (label "Application Name") |
| Logo in the top navigation bar | **Navbar Settings** | `app_logo` (label "Application Logo") |
| Header and footer of printed documents | **Letter Head** (a document you create) | `letter_head_name`, `image`, `content` (header HTML), `footer`, `is_default` |

Steps:

1. Prepare the Onebook logo as a PNG or SVG with a transparent background, and a 16 x 16 px favicon.
2. Open **Website Settings**. Attach the logo to **App Logo**, the favicon to **FavIcon**, and an image to **Splash Image** if wanted. Save.
3. Open **Navbar Settings**. Attach the logo to **Application Logo**. Save.
4. Open **System Settings** and set **Application Name**.
5. Create a **Letter Head** with the logo, tick **Default Letter Head**, and print a test Stock Entry or Work Order.
6. Reload the desk with a hard refresh (the browser caches logos).

Which of these fields the Frappe 16 desk actually shows where (for example whether the login page uses `app_logo` or `splash_image`) was **not tested** in this documentation pass. Check on the live site.

## 3. Branding this app's workspace and desktop icon

The Packing workspace, the Pack Station desktop icon and the rail entry each name an icon. All three are files in this repository, so changing them is a small code-free edit to JSON, followed by `bench migrate`.

| Item | File | Field now |
|---|---|---|
| Workspace Packing | `ob_packstation/pack_station/workspace/packing/packing.json` | `"icon": "package"` |
| Desktop icon Pack Station (icon-grid sites) | `ob_packstation/desktop_icon/pack_station.json` | `"icon": "package"`, `"icon_type": "Link"`, `"link_to": "Packing"` |
| Rail entry (apps-mode sites, mounted on ERPNext) | `ob_packstation/dock/ob_packstation/ob_packstation.json` | item `"icon": "package"` |

Options:

1. **Another stock icon.** Replace `package` with another icon name from the Frappe icon set, in all three files, so they stay consistent.
2. **A custom image.** The Desktop Icon DocType has the fields `logo_url` (Data) and `icon_image` (Attach). Set one of them on the Pack Station desktop icon (in the desk, or in the JSON). Whether the rail entry and the workspace accept a custom image is **not confirmed**; the Frappe source shows an icon name field only for those.
3. **App-provided icons.** `hooks.py` has a commented example, `app_include_icons`, that loads an SVG sprite from `public/`. This is the usual way to ship custom icons from an app. It is not enabled or tested here.

On a live site, editing the workspace or desktop icon record in the desk is quicker for a trial. Migrate overwrites desk edits of standard records, so put the final choice in the JSON files.

## 4. Not covered

- Colors and theme of the desk (Website Theme).
- Branding of the station screens beyond the login logo: see the station repository.
- Printed carton label layout: see the print format **Carton Label** in this app.
