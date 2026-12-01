# Long alerts are cut three characters too late

A long alert is longer than its channel's limit after it is cut: an SMS has 163 characters, so
the carrier sends it as two messages, and email subjects are 81 characters. Every channel cuts
the message at `LIMIT` and then adds `"..."`, so the result is three characters over the limit.

This happens in all five channels: SMS, push, pager, chat and email.
