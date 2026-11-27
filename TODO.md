## TODO

- when trying teg start_vm <NAME> - return suggestion for closest name match in available virsh VMs
- create/destroy multiple networks at a time


- create unit tests
- add semantic versioning CI/CD




## TO CHECK

- why can't I see the traffic using monitor traffic
- firewall on the libvirt bridges: libvirt installs its own iptables/nftables rules for
  `virbr*` (NAT/forwarding on `default`, filtering on other networks) - check whether these
  block or hide traffic between VMs on the p2p networks
