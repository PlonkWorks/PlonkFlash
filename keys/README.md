# Public release keys

`release-current.pub.pem` and `release-next.pub.pem` go here once Aaron has made them
(`docs/KEYS.md`). They're public halves only, safe to publish.

**Never put a private key (`.pem` without `.pub`) in this folder.** `.gitignore` refuses
`*.pem` files that aren't `*.pub.pem`, and push protection is on as a second net.
