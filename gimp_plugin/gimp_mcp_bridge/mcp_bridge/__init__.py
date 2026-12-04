"""The bridge's commands, one module per area (like the server's tools/ folder).

gimp_mcp_bridge.py (next to this folder) is the plug-in GIMP runs; it imports
these. GIMP puts the plug-in's folder first on sys.path, so `import mcp_bridge`
finds this package (verified on GIMP 3.2.6).
"""
