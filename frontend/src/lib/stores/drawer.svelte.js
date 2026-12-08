/**
 * Global slot-drawer state.
 *
 * The drawer is opened through a `?slot=` query param so a slot is linkable, but the *closed* state is
 * held here rather than inferred from the URL: a router that refuses the URL update (`goto` failing, a
 * blocked same-URL navigation) would otherwise leave the user unable to close the drawer, and a stale
 * "was closed" record would stop the same slot being reopened.
 */
let dismissed = $state(false);

export const drawer = {
	get dismissed() {
		return dismissed;
	},
	/** Called by every tile/link that opens a slot: a new request always shows the drawer again. */
	open() {
		dismissed = false;
	},
	close() {
		dismissed = true;
	}
};
