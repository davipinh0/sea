#!/bin/bash

set -e

psql -U "$POSTGRES_USER" -d sea_test -f /seed-data/schema-for-test-db.sql
echo "v1.7.0 test-db init: schema.sql loaded into sea_test"
