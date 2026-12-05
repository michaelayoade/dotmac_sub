# POP/BTS site NAS links

`network.pop_site_nas_links` owns staff changes to the existing
`NasDevice.pop_site_id` relationship. A NAS belongs to at most one site, while a
site can have any number of NAS devices. No new relationship table or migration
is needed. Subscription `provisioning_nas_device_id` remains the customer
service's NAS identity; the POP site Customer Services tab reads its site via
that NAS. A link change therefore changes the tab on the next request without
a copied customer-site assignment.

The site edit page has a separate NAS Devices form using the shared typeahead.
It shows all currently linked devices, lets staff add or remove active and
inactive devices, and submits the complete desired set. The owner locks the
site and affected NAS rows, rejects stale form snapshots and NAS devices linked
to another site, then stages updates, `nas_device.updated` events, and an attributed audit record in
one transaction. An unchanged set is a no-op. Operators must remove a NAS from
its old site before linking it to a new site. The NAS edit screen and update
API reject site reassignment; the POP/BTS site editor owns changes to existing
NAS links. NAS creation can still supply an initial site as part of device
inventory creation.

## Page contract

- **Edit page:** Network staff with `network:pop:write` may change the NAS set.
  Search uses the shared NAS typeahead; selected rows have Remove actions.
  Failed or stale submissions return to the edit page with a specific message.
- **Information tab:** Readable with `network:pop:read`. The NAS section sits
  between Site Information and Wireless Masts, ordered by name and ID. Search
  loads the NAS list fragment after a short typing delay, without rebuilding
  the site page or pinging every NAS. Search matches NAS name, code, and IP
  address and stays applied across pagination.
  The list shows five rows by default and offers 5, 10, 50, or 100 per page
  with previous and next links. Both active and inactive linked devices remain
  visible, with status shown. Empty sites and searches with no matches have
  distinct empty states.
- **Customer Services tab:** Each subscription whose provisioning NAS has this
  `pop_site_id` appears, including services on inactive linked NAS devices.
  The service list and map markers are read fresh from authoritative NAS and
  subscription rows on each page request.
- **Hardware tab:** NAS ping badges use the latest stored network-monitoring
  observation. Opening the site does not run synchronous ping probes.

Read freshness is request-time. Drift is a NAS link missing from the site list
or its subscription services. Rebuild by rerunning the paged NAS query and
Customer Services query; the network operations owner repairs an incorrect
link through the same command.
