# Hermes one-time fresh start

To rebuild Hermes from clean settings and an empty local database, set the private hosting environment variable:

`HERMES_FRESH_START=true`

Then restart/redeploy the bot once.

On the first startup only, Hermes will:
- load the committed default configuration;
- create a new empty Hermes database (including empty wallet balances);
- skip restoring older Telegram database/config backups;
- upload and pin the new database/config snapshots before registering customer handlers.

The one-time completion marker is stored in the persistent `data` directory. After the clean snapshots are confirmed, future restarts will use normal Telegram backup restoration even if the environment variable remains set.

This does not delete or modify AliHapp accounts. It only resets Hermes-local records and replaces the pinned database/config backups in the configured storage channels. Keep the hosting volume mounted so the completion marker and live database persist.
