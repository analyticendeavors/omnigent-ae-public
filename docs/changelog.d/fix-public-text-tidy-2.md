feature: deploy

Plainer wording before a public release (2027-01-01, no core patch): a few feature pages and code comments described the owner's own setup instead of the feature. They now say what the feature does, and the check-in page links both of its patches. Text only; nothing behaves differently.

The first start on a new machine works again (2027-01-01, no core patch): the Quick start's `deploy/compose.sh up -d` could not start the server, because the container masks a file and a folder inside the deploy state folder and only the automatic updater created them. `compose.sh` now creates both before it starts anything, and says what to run when an earlier failed start left the folder to root. An installation where the updater had already run was not affected.
