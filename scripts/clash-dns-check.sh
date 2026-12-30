#!/bin/bash
# Read-only macOS diagnostic for Clash / Mihomo TUN + Fake-IP DNS health.
# Does not modify proxy config, routing, or network interfaces.
# Override defaults via:
#   CLASH_DNS_PORT=5335 CLASH_HTTP_PROXY=http://127.0.0.1:7890 ./clash-dns-check.sh
set -u
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export LC_ALL=C

DNS_PORT="${CLASH_DNS_PORT:-5335}"
HTTP_PROXY_URL="${CLASH_HTTP_PROXY:-http://127.0.0.1:7890}"

date '+%F %T %Z'
dns=$(scutil --dns | awk '/nameserver\[0\]/{print $3;exit}')
echo "System primary DNS: ${dns:-none}"
if [[ "$dns" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    route -n get "$dns" 2>/dev/null | awk '/interface:/{print "DNS route interface: "$2}'
else
    echo "DNS is IPv6 or unavailable; check route manually."
fi

for host in chatgpt.com api.anthropic.com; do
    echo "$host"
    cached=$(dscacheutil -q host -a name "$host" | awk '$1=="ip_address:" || $1=="ipv6_address:"{print $2}' | head -3 | xargs)
    echo "  macOS resolver: ${cached:-no answer}"
    for proto in +notcp +tcp; do
        for target in core system; do
            opt=(-p 53)
            if [ "$target" = core ]; then opt=(@127.0.0.1 -p "$DNS_PORT"); fi
            ans=$(dig "${opt[@]}" "$host" A "$proto" +tries=1 +timeout=2 +short 2>/dev/null | awk '/^[0-9]+\./{print;exit}')
            case "$ans" in
                198.18.*) tag='Fake-IP (OK)' ;;
                '') tag='no answer' ;;
                *) tag='not Fake-IP (verify fake-ip-filter, TUN, and DNS hijack)' ;;
            esac
            if [ "$proto" = +tcp ]; then label=TCP; else label=UDP; fi
            echo "  $target $label: $ans $tag"
        done
    done
done

for mode in TUN local; do
    if [ "$mode" = TUN ]; then args=(--noproxy '*'); else args=(--noproxy '' --proxy "$HTTP_PROXY_URL"); fi
    curl -q -IsS --connect-timeout 4 --max-time 8 "${args[@]}" -o /dev/null -w "$mode HTTPS %{http_code} %{remote_ip} %{time_total}s\n" https://chatgpt.com/
    echo "  curl exit code: $?"
done
