# normalize() adds a second country code

`normalize("+1 (555) 010-0199")` returns `"+115550100199"`. The number already has the country
code, so it should return `"+15550100199"`. `normalize("1-555-010-0199")` has the same problem.

An 11-digit number that does not start with 1 is not a US number and should raise
`ValueError`.
