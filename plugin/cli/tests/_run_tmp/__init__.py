"""`python -m unittest discover` over the tests folder imports no parent
package, but it imports every subpackage, whatever the file pattern, in name
order before the test modules. This one makes the discovery a test run of
`runtmp`."""

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import runtmp  # noqa: E402

runtmp.install()
