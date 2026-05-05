#!/usr/bin/env sh
set -eu

mkdir -p infra/guacamole/init
docker run --rm guacamole/guacamole:1.5.5 /opt/guacamole/bin/initdb.sh --mysql > infra/guacamole/init/001-initdb.sql
echo "Schéma Guacamole généré dans infra/guacamole/init/001-initdb.sql"
