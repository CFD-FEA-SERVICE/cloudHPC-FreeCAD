# SPDX-License-Identifier: GPL-3.0-or-later
# cloudHPC add-on for FreeCAD - GUI registration
#
# Adds the command "cloudHPC_Run" (opens the cloudHPC panel):
#   - in the CfdOF toolbar and menu
#   - in the FEM "Solve" toolbar and menu, next to "Run solver"
#   - in Tools menu of every workbench
# No separate workbench: the panel stays open while you work in CfdOF or FEM.

import os

import FreeCAD
import FreeCADGui

import cloudhpc_fc as _cloudhpc  # Mod/cloudHPC is on sys.path (InitGui has no reliable __file__)

_ADDON_DIR = os.path.dirname(os.path.dirname(os.path.abspath(_cloudhpc.__file__)))


class CloudHPCRunCommand:
    def GetResources(self):
        return {
            "Pixmap": os.path.join(_ADDON_DIR, "Resources", "icons", "cloudhpc.svg"),
            "MenuText": "Run on cloudHPC",
            "ToolTip": "Upload the CfdOF / FEM case to cloudHPC, run it and download the results",
        }

    def Activated(self):
        import cloudhpc_fc
        cloudhpc_fc.show()

    def IsActive(self):
        return FreeCAD.ActiveDocument is not None


class CloudHPCManipulator:
    """Puts the command in existing toolbars/menus (FreeCAD 1.0+)."""

    def modifyToolBars(self):
        return [
            {"append": "cloudHPC_Run", "toolBar": "CfdOF"},
            {"insert": "cloudHPC_Run", "toolItem": "FEM_SolverRun"},
        ]

    def modifyMenuBar(self):
        return [
            {"append": "cloudHPC_Run", "menuItem": "CfdOF_SolverControl"},
            {"insert": "cloudHPC_Run", "menuItem": "FEM_SolverRun", "after": ""},
            {"insert": "cloudHPC_Run", "menuItem": "Std_DlgParameter"},
        ]


FreeCADGui.addCommand("cloudHPC_Run", CloudHPCRunCommand())

if hasattr(FreeCADGui, "addWorkbenchManipulator"):
    FreeCADGui.addWorkbenchManipulator(CloudHPCManipulator())
else:
    FreeCAD.Console.PrintWarning("cloudHPC: FreeCAD 1.0 or newer is needed for the toolbar button. "
                                 "Run 'import cloudhpc_fc; cloudhpc_fc.show()' in the Python console.\n")
