"""One switch for the faults 1.0.3 had too.

They were found while the Mac version was being checked, in code that every
system shares, and 1.1.0 mends them on all of them. The old halves stay for one
release: with this off Goldwing does what 1.0.3 did, so something odd in 1.1.0
can be tried both ways. After that the switch goes, and the old halves with it.

Read as ``repairs.ON`` where it is used, never copied into a name of its own,
so a test can turn it either way.
"""

from __future__ import annotations

ON = True
