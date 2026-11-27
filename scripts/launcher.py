"""PyInstaller entry point."""

import sys

if any(arg.startswith("--selfcheck") for arg in sys.argv[1:]):
    from pkuhpc_g16.selfcheck import main as selfcheck_main

    raise SystemExit(selfcheck_main())

from pkuhpc_g16.app import main 

raise SystemExit(main()) 
