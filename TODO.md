## TODO

- integration test on a real KVM host in CI (GitHub runners have /dev/kvm): boot an ubuntu24 VM
  from the cloud image and ssh in, as a manual or nightly job

## TO CHECK

- why can't I see the traffic using monitor traffic
- firewall on the libvirt bridges: libvirt installs its own iptables/nftables rules for
  `virbr*` (NAT/forwarding on `default`, filtering on other networks) - check whether these
  block or hide traffic between VMs on the p2p networks
