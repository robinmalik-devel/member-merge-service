#!/bin/bash
set -e
TAG="v$(date +%H%M%S)"
IMG="invoice9c74e68e.azurecr.io/takehome:$TAG"
docker buildx build --platform linux/amd64 -t "$IMG" --push .
az containerapp update -n takehome-api -g invoice-review --image "$IMG" -o none
echo "Deployed $TAG"
