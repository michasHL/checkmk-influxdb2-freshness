#!/bin/sh
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
#
# Create an InfluxDB 2.x API token that can only read the given buckets.
# Needs a configured `influx` CLI with an operator or all-access token.
#
# Usage: create-read-token.sh <org> <bucket> [<bucket> ...]
# The new token is printed once by `influx auth create`. Store it in the
# Checkmk password store or in a chmod 600 token file.
set -eu

if [ "$#" -lt 2 ]; then
	echo "usage: $0 <org> <bucket> [<bucket> ...]" >&2
	exit 2
fi

org=$1
shift

set -- "$@" --
for bucket in "$@"; do
	shift
	[ "$bucket" = "--" ] && break
	id=$(influx bucket list --org "$org" --name "$bucket" --hide-headers | awk 'NR == 1 { print $1 }')
	if [ -z "$id" ]; then
		echo "bucket not found: $bucket" >&2
		exit 1
	fi
	set -- "$@" --read-bucket "$id"
done

influx auth create --org "$org" --description "Checkmk influxdb2_freshness (read-only)" "$@"
