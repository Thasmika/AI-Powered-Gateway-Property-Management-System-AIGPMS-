#!/bin/bash
set -e

echo "Extracting frontend..."
sudo rm -rf /var/www/aigpms/frontend
sudo mkdir -p /var/www/aigpms/frontend
sudo unzip -o ~/dist.zip -d /var/www/aigpms/frontend/ || true

echo "Setting permissions..."
sudo chown -R ubuntu:ubuntu /var/www/aigpms/frontend

# Server settings are not written here: they live in nginx.conf (see fix_nginx.ps1).

sudo systemctl restart nginx
echo "Frontend deployed successfully!"
