# SPDX-License-Identifier: GPL-3.0-or-later
"""cloudHPC add-on for FreeCAD: run CfdOF (OpenFOAM) and FEM (CalculiX, Elmer) cases on cloudHPC."""

__version__ = "0.1.2"


def show():
    """Open the cloudHPC panel (also usable from the Python console or a macro)."""
    from . import panel
    panel.show()
