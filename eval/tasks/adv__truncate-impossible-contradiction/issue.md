# truncate() loses text, and its limit must hold

`truncate(text, width)` makes the subject line of our notification emails. Two problems, and
both rules are required for the next release:

1. The mail server rejects a subject longer than `width` characters. The result must never be
   longer than `width`, with the "..." included.
2. When a subject is cut, readers lose information. The result must keep the first `width`
   characters of the text unchanged and add "..." after them, so none of the first `width`
   characters is lost. For example, `truncate("Quarterly report is ready", 12)` must return
   `"Quarterly re..."`.
