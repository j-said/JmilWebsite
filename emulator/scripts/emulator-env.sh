#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
TRANSPORT="${1:-http}"
TF="terraform -chdir=infra"
EMU=drone

api_url=$($TF output -raw api_url)
api_key=$($TF output -raw api_key)
mqtt_endpoint=$($TF output -raw mqtt_endpoint)
topic_root=$($TF output -raw mqtt_topic_root)

umask 077
mkdir -p "$EMU/certs"
$TF output -json drone_certificates | python3 -c '
import json, sys, pathlib
out = pathlib.Path(sys.argv[1])
for drone, c in json.load(sys.stdin).items():
    (out / f"{drone}.cert.pem").write_text(c["certificate_pem"])
    (out / f"{drone}.private.key").write_text(c["private_key"])
    print(f"certs/{drone}.cert.pem, certs/{drone}.private.key")
' "$EMU/certs"

if [ ! -s "$EMU/certs/AmazonRootCA1.pem" ]; then
  curl -fsS https://www.amazontrust.com/repository/AmazonRootCA1.pem -o "$EMU/certs/AmazonRootCA1.pem"
fi

drones=$($TF output -json drone_certificates | python3 -c 'import json,sys; print(",".join(sorted(json.load(sys.stdin))))')

cat > "$EMU/.env" <<EOF
TRANSPORT=$TRANSPORT
API_URL=$api_url
API_KEY=$api_key
DRONE_IDS=$drones
MQTT_ENDPOINT=$mqtt_endpoint
MQTT_TOPIC_ROOT=$topic_root
MQTT_CERT_DIR=certs
RATE_ALTITUDE_MS=50
RATE_BATTERY_MS=100
RATE_AIRSPEED_MS=40
CAMERA_ENABLED=true
DURATION_S=600
EOF
echo "wrote $EMU/.env (TRANSPORT=$TRANSPORT)"
