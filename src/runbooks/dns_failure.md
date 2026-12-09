---
title: "DNS resolution failing"
categories: [dns_failure]
---
## Symptoms
Errors like 'no such host' or 'server misbehaving'; CoreDNS may loop.
## Check
- CoreDNS pod logs and ConfigMap (loop plugin); pod events.
## Usual causes
CoreDNS forwarding to itself, kube-dns Service without endpoints, NetworkPolicy blocking port 53.
## Safe fix
Correct the Corefile or policy named in the evidence.
