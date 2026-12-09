### Pack Station

Weigh and pack station

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch main
bench install-app ob_packstation
```

### Station API user

Each pack station posts cartons as its own API user, linked on the Pack Station record (`api_user`, unique per station).
Create that user with no roles at all: the API only needs the session user to match an enabled Pack Station, and it writes with its own permission bypass, so it can read and change nothing else in ERPNext.
Never copy a System Manager token onto the station Raspberry Pis: 35 stations would then hold full admin access, and a lost SD card would hand out the whole site.
Revoke a lost station by disabling its Pack Station record or regenerating that user's API secret.
Set `erp_url` in the station config to an `https://` address everywhere except the closed LAN demo, because the token is sent on every request and the operator list carries the PIN and badge hashes.

Cartons are the proof record: weights, counts, item and times are read-only, cannot be deleted by any role, and every desk change to a Pack Station or Carton is tracked in its version history.

### Pack Operators

A Pack Operator (Operator or Supervisor) logs in at a station by tapping their name and entering a 4 to 6 digit PIN, or by scanning their ID badge.
Set the PIN and badge with **Set PIN** / **Set Badge** on the operator form (System Manager only, `set_pin` / `set_badge`, POST only); only salted PBKDF2-SHA256 hashes (200,000 iterations) are stored, never the PIN or the badge code, and the hashes are hidden fields no role can read in the desk. A badge code is 8 to 64 printable characters and belongs to one operator. The badge salt is one per site, derived from the site's encryption key and then stored.
Untick **All Stations** to list the stations an operator may use. Operators cannot be deleted: untick **Enabled**; stations drop them at their next config pull.
Stations fetch their operators with `get_station_operators` (station API user only, POST only), cache them and check PINs offline. Each Carton records who packed it (`operator`, logged in when it opened) and who closed it (`closed_by`); both are read-only. An operator id the ERP does not know is left out of the link and noted for review, never refused.
A short PIN can be brute-forced from its hash by anyone holding a station's database: treat a lost station like a lost key and change the PINs of its operators.

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/ob_packstation
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade

### License

mit
