# SPDX-License-Identifier: GPL-3.0-or-later
# cloudHPC add-on for FreeCAD - GUI registration
#
# Adds the command "cloudHPC_Run" (opens the cloudHPC panel):
#   - in the CfdOF toolbar and menu
#   - in the FEM "Solve" toolbar and menu, next to "Run solver"
#   - in the Tools menu of every workbench
#
# NOTE: FreeCAD runs this file with exec() inside a function, so names defined
# at the top level of this file are NOT visible inside the class methods.
# Every method imports what it needs.


class CloudHPCRunCommand:
    def GetResources(self):
        import os
        import cloudhpc_fc
        base = os.path.dirname(os.path.dirname(os.path.abspath(cloudhpc_fc.__file__)))
        return {
            "Pixmap": os.path.join(base, "Resources", "icons", "cloudhpc.svg"),
            "MenuText": "Run on cloudHPC",
            "ToolTip": "Upload the CfdOF / FEM case to cloudHPC, run it and download the results",
        }

    def Activated(self):
        import cloudhpc_fc
        cloudhpc_fc.show()

    def IsActive(self):
        return True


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


# Top-level code only (no helper functions: they would not see the classes above)
import FreeCAD
import FreeCADGui

if "cloudHPC_Run" in FreeCADGui.listCommands():
    # a second copy of the add-on (or a manual re-run): register nothing twice
    import cloudhpc_fc
    FreeCAD.Console.PrintWarning(
        "cloudHPC: the add-on is installed twice in the Mod folder. Keep only one copy "
        "(the one in use is " + cloudhpc_fc.__file__ + ") and restart FreeCAD.\n")
elif hasattr(FreeCADGui, "addWorkbenchManipulator"):
    FreeCADGui.addCommand("cloudHPC_Run", CloudHPCRunCommand())
    FreeCADGui.addWorkbenchManipulator(CloudHPCManipulator())
    FreeCAD.Console.PrintLog("cloudHPC: command and menu entries registered\n")
else:
    FreeCADGui.addCommand("cloudHPC_Run", CloudHPCRunCommand())
    FreeCAD.Console.PrintWarning(
        "cloudHPC: FreeCAD 1.0 or newer is needed for the menu/toolbar entries. "
        "Open the panel with 'import cloudhpc_fc; cloudhpc_fc.show()' in the Python console.\n")
