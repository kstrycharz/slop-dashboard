#!/bin/bash
# Restrict Docker container egress to whitelisted domains only.
# Run on the Linux host after `docker compose up`.
# Requires iptables. Run as root.

set -e

echo "[firewall] Setting up egress rules for dashboard containers..."

# Resolve allowed hosts to IPs
ROBINHOOD_IPS=$(dig +short api.robinhood.com phoenix.robinhood.com bonfire.robinhood.com | sort -u)
OPEN_METEO_IPS=$(dig +short api.open-meteo.com | sort -u)
YAHOO_IPS=$(dig +short query1.finance.yahoo.com query2.finance.yahoo.com | sort -u)

# Get the robinhood_egress and news_egress bridge network interfaces
RH_IFACE=$(docker network inspect dashboard-api_robinhood_egress -f '{{.Id}}' | head -c 12)
RH_IFACE="br-${RH_IFACE}"

NEWS_IFACE=$(docker network inspect dashboard-api_news_egress -f '{{.Id}}' | head -c 12)
NEWS_IFACE="br-${NEWS_IFACE}"

echo "[firewall] Robinhood egress interface: $RH_IFACE"
echo "[firewall] News egress interface: $NEWS_IFACE"

# Block all outbound from robinhood_egress by default, then whitelist
iptables -I FORWARD -i "$RH_IFACE" -j DROP

for ip in $ROBINHOOD_IPS; do
    echo "[firewall] Allowing Robinhood IP: $ip"
    iptables -I FORWARD -i "$RH_IFACE" -d "$ip" -j ACCEPT
done

# Allow DNS (needed for initial resolution)
iptables -I FORWARD -i "$RH_IFACE" -p udp --dport 53 -j ACCEPT
iptables -I FORWARD -i "$RH_IFACE" -p tcp --dport 53 -j ACCEPT

# News egress: allow Open-Meteo, Yahoo Finance, RSS sources (broader — HTTP/HTTPS)
# Block only obvious C2/exfil destinations
# For now: allow all HTTP/HTTPS from news container, restrict to port 80/443
iptables -I FORWARD -i "$NEWS_IFACE" -p tcp --dport 443 -j ACCEPT
iptables -I FORWARD -i "$NEWS_IFACE" -p tcp --dport 80 -j ACCEPT
iptables -I FORWARD -i "$NEWS_IFACE" -p udp --dport 53 -j ACCEPT
iptables -I FORWARD -i "$NEWS_IFACE" -j DROP

echo "[firewall] Rules applied. Run 'iptables -L FORWARD' to verify."
echo "[firewall] NOTE: Rules are not persistent. Use iptables-save or ufw to persist."
