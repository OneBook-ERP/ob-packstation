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
Set `erp_url` in the station config to an `https://` address everywhere except the closed LAN demo, because the token is sent on every request.

Cartons are the proof record: weights, counts, item and times are read-only, cannot be deleted by any role, and every desk change to a Pack Station or Carton is tracked in its version history.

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
