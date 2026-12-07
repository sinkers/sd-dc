"""ref-arch generator package.

    refarch.core       generate(request, catalogue) -> layout dict. Pure Python + standard library, no file access
                       (runs in Pyodide in the builder page). One self-contained file.
    refarch.catalogue  builds the catalogue dict from the YAML under catalogue/ and equipment/models/ (needs PyYAML).

`load_equipment()` is kept for older tools (to_netbox_devicetypes.py).
"""


def load_equipment():
    from .catalogue import load_equipment as _le
    return _le()
