# Rail fares source archive

`RJFAF952.zip` is the supplied RJFAF952 fares distribution. It contains all 24
original text files, compressed from 282,723,025 bytes to keep the individual
Git object below GitHub's 100 MB limit.

The app reads it directly (no extraction): `app/rail_fares.py` builds
`data/rail_fares.sqlite` from the newest `RJFAF*.zip` here, in the background
after start-up. To update fares, add the new distribution here and remove the
old one. It must stay outside `data/`, which the Render disk is mounted over.
