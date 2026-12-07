#!/bin/sh
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
#
# Run a Python script in a container, to test the agent plugin on an old Python.
# real_influxdb.py uses it as PLUGIN_PYTHON. The repository and $MK_CONFDIR are
# mounted read-only at the same paths, and the container uses the host network.
# The container runs as the calling user, because the agent plugin refuses
# config files that are not owned by root or by the user it runs as.
#
# Usage: PYTHON_IMAGE=python:3.8-slim docker_python.sh <script> [args...]
set -eu

repo=$(cd "$(dirname "$0")/../.." && pwd)
confdir=${MK_CONFDIR:-$repo}

exec docker run --rm --network host \
	--user "$(id -u):$(id -g)" \
	-e MK_CONFDIR \
	-v "$repo:$repo:ro" \
	-v "$confdir:$confdir:ro" \
	"${PYTHON_IMAGE:-python:3.8-slim}" python3 "$@"
