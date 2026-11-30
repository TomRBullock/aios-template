#!/bin/bash
# Stop hook. It used to remind the user about uncommitted changes; system/bin/vault-commit.sh now
# snapshots the vault every morning, so there is nothing to nag about.
exit 0
