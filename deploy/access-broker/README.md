# Access broker (2026-12-24)

A small Azure Function that runs three listed jobs for an agent box that holds no Azure rights:

- `store_key`: copy one listed secret from the source vault to the target vault, reload the app's
  Key Vault references and restart the app.
- `set_limit`: change one listed whole-number setting of the app, inside its min and max.
- `restart`: inside a window of at most 60 minutes, at most 5 restarts, 120 seconds apart.

At most 10 jobs and 10 restarts a UTC day. It limits which jobs can run, within daily caps. It is not a barrier against hostile code on the host.

## What the Function's identity may do

The template grants this to the Function's own identity and to nobody else. The Azure roles are
wider than the jobs need, so treat the Function's identity and code as sensitive.

- **On its own storage account:** read and write its blobs and tables (the deploy zip, and one
  table of job records that never holds a value).
- **On the target app:** restart it; list its configuration; write its app settings one at a time.
  The broker cannot write the whole settings list at once and must never be given that right. The
  role's `config/appsettings/*` is what covers the one-setting write (measured 2026-12-24),
  although Microsoft's permission list suggests otherwise; do not swap it for the listed actions.
- **On each listed secret of the target vault:** set a new value. It cannot read, list or delete.
- **On the source vault:** read secrets, any in that vault, so use one that holds only the secrets
  the jobs need. It cannot list or write.

## Before you start

On the owner's Windows desktop, in PowerShell: Azure CLI signed in (`az login`), git, and Python
3.12 with pip. You need Owner (or Contributor plus User Access Administrator) on the resource
groups of the broker, the target app and the target vault, and the right to set access policies on
the source vault. Check the vaults first:

- The source vault must use **access policies** and the target vault **Azure RBAC**
  (`az keyvault show -n <vault> --query properties.enableRbacAuthorization`: false, then true).
  An access policy on an RBAC vault does nothing.
- Each listed secret should already exist in both vaults, and the target app must reference the
  target secret **without a version**, or a reload keeps the old key.

The box key comes first, once, on the box (bash), where `az` can write the vault the box reads:

```bash
AE_VAULT_NAME=<vault> python3 deploy/access-broker/box-key.py
```

It stores `ae-access-broker-box-key` and prints only `BROKER_BOX_KEY_SHA256=<64 hex>`. Keep that
line for the parameter file. The hex is not the key.

## 1. Build the zip

Run from a folder outside the clone that holds nothing else, with the script copied from the
commit you read.

```powershell
git -C <clone> checkout <40 hex commit>
New-Item -ItemType Directory <work>
Copy-Item <clone>\deploy\access-broker\build_zip.py <work>
New-Item -ItemType File <work>\expected.txt
cd <work>
python -I build_zip.py --commit <40 hex commit> --repo <clone> --out <work>\out --expected <work>\expected.txt
```

The first build refuses and prints every package of the lock. Read the list, run again with
`--accept-changes`, and save the list (one `name==version` a line) in `expected.txt`. Later builds
refuse on any change until you accept it.

## 2. Preview and deploy the template

Copy the template out of the clone, so real names are never committed and the tree stays clean:

```powershell
Copy-Item <clone>\deploy\access-broker\main.bicep <work>
Copy-Item -Recurse <clone>\deploy\access-broker\modules <work>\modules
Copy-Item <clone>\deploy\access-broker\main.example.bicepparam <work>\main.bicepparam
notepad <work>\main.bicepparam
az account set --subscription <subscription>
az group create -n <broker group> -l <region>
az deployment group what-if -g <broker group> -n main -p <work>\main.bicepparam
az deployment group create -g <broker group> -n main -p <work>\main.bicepparam
```

The broker, the target app and both vaults must be in that one subscription. In the what-if,
expect new resources only in the broker group, plus two custom roles, their assignments and one
added access policy. Anything modifying the target app or a vault itself is wrong: stop.

## 3. Deploy the zip

The Flex plan runs the app from the uploaded package. Remote build stays off, because the zip
already holds the hashed packages.

```powershell
az functionapp deployment source config-zip -g <broker group> -n <function app> --src <work>\out\<zip name> --build-remote false
az functionapp restart -g <broker group> -n <function app>
```

## 4. Check it

```powershell
$url = az deployment group show -g <broker group> -n main --query properties.outputs.url.value -o tsv
curl.exe -s -i --max-time 90 "$url/v1/lists"
```

Expected: `401` and `{"error":"unauthorized"}`. `503` and `{"error":"off"}` means the settings
were refused (a list too long, a duplicate, a setting name the broker will not touch, a bad hash).
`404` means the zip did not load.

## The token trap

A token issued before a role change keeps the old rights and can be refused for more than 10
minutes. **Restart the Function after any change of rights**
(`az functionapp restart -g <broker group> -n <function app>`), and allow a few minutes before
you call a refusal a fault.

## Change a list later

Edit `<work>\main.bicepparam` (copy `main.bicep` and `modules` again if the repo changed), run the
what-if, the create and the restart above. A new secret gets its own right. **A removed secret
keeps its right until you delete it**, because a deployment only adds:

```powershell
$principal = az functionapp identity show -g <broker group> -n <function app> --query principalId -o tsv
az role assignment list --assignee $principal --all --query "[].{assignmentId:id, scope:scope}" -o table
az role assignment delete --ids <id of the removed secret's assignment>
```

A new box key: `box-key.py --rotate` on the box, put the new hex in the parameter file, deploy.

## Remove everything

Note the identity and the two role names first; they are gone once the Function and the group are
deleted. Delete only those two role definitions: others may be named alike. The names are empty
when the last `main` deployment failed; then the block deletes nothing. Run the create of step 2
until it succeeds, and paste the block again.

```powershell
$principal = az functionapp identity show -g <broker group> -n <function app> --query principalId -o tsv
$appRole = az deployment group show -g <broker group> -n main --query properties.outputs.appRoleName.value -o tsv
$vaultRole = az deployment group show -g <broker group> -n main --query properties.outputs.vaultRoleName.value -o tsv
if ($appRole -and $vaultRole) {
  az role assignment list --assignee $principal --all --query "[].id" -o tsv | ForEach-Object { az role assignment delete --ids $_ }
  az keyvault delete-policy --name <source vault> --object-id $principal
  az role definition delete --name $appRole --scope "/subscriptions/<subscription>/resourceGroups/<target app group>"
  az role definition delete --name $vaultRole --scope "/subscriptions/<subscription>/resourceGroups/<target vault group>"
  az group delete -n <broker group>
} else {
  Write-Warning "A role name is empty, so nothing was deleted."
}
```

The group holds the storage, logs, Function and budget. Last, delete the box's key:
`az keyvault secret delete --vault-name <vault> --name ae-access-broker-box-key`.

## Cost, logs, limits

A 5 dollar monthly budget mails the address in the parameter file; it warns, it does not stop
anything. Logs stay 30 days with a 0.1 GB daily cap and hold exception class names and fixed words
only. The job records stay 90 days. The template needs the Bicep CLI (`az bicep install`).
"Stored and reloaded" does not prove the app uses the new key; check the app itself.

Tests: `just access-broker-test` (fakes only, nothing calls Azure).
