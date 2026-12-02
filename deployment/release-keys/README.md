# Release keys

`allowed_signers` lists the public SSH keys allowed to sign OK-Tools
release tags (`vX.Y.Z`, `stable-vX.Y.Z`). A server installs a tag only when
`git verify-tag` finds its signature from one of these keys
(`deployment/scripts/release.py verify`).

One line per key, as `ssh-keygen -Y` expects it:

    oktools-release namespaces="git" ssh-ed25519 AAAA... OK-Tools release

The first word is only a name for the key (not an e-mail address: the
repository is public).

- Only public keys. The private key stays on the maintainer's computer,
  protected with a passphrase, and is never copied to a server.
- Add a key: append its line, commit, push; servers get it with their next
  update.
- A lost or stolen key: delete its line at once and release with a new key.
