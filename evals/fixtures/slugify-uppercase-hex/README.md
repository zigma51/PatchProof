# Uppercase hexadecimal character references

Historical python-slugify bug fixed by [PR #195](https://github.com/un33k/python-slugify/pull/195). The fixture manifest pins the fix's parent and records the MIT license. The source checkout is fetched separately into `.local/checkouts/`.

The regression models the reported behavior. Independent examples cover other references, Unicode, invalid references, legacy behavior, the hexadecimal opt-out and empty input. The reference revision is for evaluation preparation only.
