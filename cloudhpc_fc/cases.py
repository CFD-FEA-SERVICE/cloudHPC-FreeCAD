# SPDX-License-Identifier: GPL-3.0-or-later
# cloudHPC add-on for FreeCAD - case detection and packaging
#
# This module has no GUI code and imports FreeCAD only inside the detect_*
# functions, so the packaging part can be tested outside FreeCAD.
#
# Case kinds
#   "cfdof"    CfdOF (OpenFOAM) analysis: solver case dir + mesh case dir
#   "openfoam" plain OpenFOAM case chosen by hand (0/ constant/ system/)
#   "calculix" FEM workbench, CalculiX solver (.inp)
#   "elmer"    FEM workbench, Elmer solver (case.sif + mesh files)
#   "dualsphysics" DesignSPHysics case (folder with <name>_Def.xml, saved by
#              DesignSPHysics) or a DualSPHysics case chosen by hand
#
# CfdOF packaging (what is uploaded):
#   <root>/0, constant, system     the CfdOF solver case
#   <root>/Allrun.cfdof            CfdOF's own Allrun, made portable
#   <root>/meshCase/...            CfdOF's mesh case (its Allmesh made portable)
#   <root>/Allrun                  small wrapper written here: meshes on the cloud
#                                  if the mesh is not ready, then runs Allrun.cfdof
# cloudHPC runs Allrun instead of its standard sequence and adapts
# system/decomposeParDict to the physical cores before starting.

import fnmatch
import io
import os
import re
import tarfile
import time

KIND_LABEL = {
    "cfdof": "CfdOF (OpenFOAM)",
    "openfoam": "OpenFOAM case",
    "calculix": "FEM - CalculiX",
    "elmer": "FEM - Elmer",
    "dualsphysics": "DesignSPHysics (DualSPHysics)",
}

# files/folders never uploaded
COMMON_EXCLUDE = ["processor*", "log.*", "*.part", "upload.tar.gz", "__pycache__", ".git",
                  "postProcessing", "dynamicCode", "*.foam.bak"]
CALCULIX_RESULTS = ["*.frd", "*.dat", "*.sta", "*.cvg", "*.12d", "*.vtu", "*.vtm", "*.vtk",
                    "*.rout", "spooles.out", "*.out", "*.eig", "*.rin"]
# DesignSPHysics: the <name>_out folder holds local results; FreeCAD files are not needed
DSPH_EXCLUDE = ["*_out", "*.FCStd", "*.FCBak", "*.FCStd1"]
ELMER_RESULTS = ["*.vtu", "*.pvtu", "*.vtm", "*.result", "*.ep", "results", "scalars",
                 "ELMERSOLVER_OUTPUT*"]

_TIME_DIR = re.compile(r"^[-+]?\d+(\.\d+)?([eE][-+]?\d+)?$")


class CaseError(Exception):
    pass


class Case:
    """Everything needed to launch: kind, local dirs, mesh info, warnings."""

    def __init__(self, kind, case_dir, name, mesh_dir=None, mesh_utility=None,
                 analysis_label="", warnings=None, analysis=None):
        self.kind = kind
        self.case_dir = case_dir
        self.name = name
        self.mesh_dir = mesh_dir
        self.mesh_utility = mesh_utility      # snappyHexMesh / cfMesh / gmsh / None
        self.analysis_label = analysis_label
        self.warnings = warnings or []
        self.analysis = analysis              # FreeCAD object (not used in packaging)

    # mesh state ----------------------------------------------------------------
    def mesh_ready(self):
        if self.kind == "cfdof" and self.mesh_dir:
            return _has_polymesh(self.mesh_dir)
        if self.kind == "openfoam":
            return _has_polymesh(self.case_dir)
        return True

    def mesh_only_possible(self):
        return self.kind == "cfdof" and self.mesh_utility in ("snappyHexMesh", "cfMesh") \
            and self.mesh_dir and os.path.isdir(self.mesh_dir)

    def describe(self):
        txt = f"{KIND_LABEL.get(self.kind, self.kind)}: {self.case_dir}"
        if self.kind == "cfdof":
            txt += f"\nMesher: {self.mesh_utility or '?'} - mesh " + \
                   ("ready" if self.mesh_ready() else "not generated yet")
        return txt


def _has_polymesh(d):
    pm = os.path.join(d, "constant", "polyMesh")
    return os.path.isfile(os.path.join(pm, "faces")) or os.path.isfile(os.path.join(pm, "faces.gz"))


def sanitize_folder(name):
    """Storage folder name: safe characters only; sub-folders allowed with '/'
    (e.g. projects/beam_01). No spaces, no leading/trailing or double slashes."""
    parts = []
    for part in name.replace("\\", "/").split("/"):
        part = re.sub(r"[^A-Za-z0-9._-]+", "_", part.strip()).strip("._-")
        if part:
            parts.append(part[:80])
    return "/".join(parts)[:200] or "freecad_case"


def default_folder(case):
    stamp = time.strftime("%Y%m%d-%H%M")
    name = case.name
    doc = getattr(getattr(case, "analysis", None), "Document", None)
    if case.kind == "cfdof" and doc is not None:
        # CfdOF names every case "case": prefix the FreeCAD document name
        name = f"{doc.Name}_{name}"
    return sanitize_folder(f"{name}_{stamp}")


# ---------------------------------------------------------------------------
# Detection inside FreeCAD
# ---------------------------------------------------------------------------
def detect():
    """Return a Case for the analysis the user is working on, or raise CaseError."""
    import FreeCAD
    import FreeCADGui

    doc = FreeCAD.ActiveDocument
    if doc is None:
        raise CaseError("No document open")

    cfd = [o for o in doc.Objects if getattr(getattr(o, "Proxy", None), "Type", None) == "CfdAnalysis"]
    fem = [o for o in doc.Objects if o.TypeId == "Fem::FemAnalysis"
           or (o.TypeId == "Fem::FemAnalysisPython" and getattr(getattr(o, "Proxy", None), "Type", "") != "CfdAnalysis")]

    # 1. selected analysis, 2. active workbench, 3. whatever exists
    sel = [s for s in FreeCADGui.Selection.getSelection() if s in cfd or s in fem]
    wb = ""
    try:
        wb = FreeCADGui.activeWorkbench().name()
    except Exception:
        pass

    if sel:
        target = sel[0]
    elif cfd and (wb == "CfdOFWorkbench" or not fem):
        target = next((o for o in cfd if getattr(o, "IsActiveAnalysis", False)), cfd[0])
    elif fem:
        target = None
        try:
            import FemGui
            target = FemGui.getActiveAnalysis()
        except Exception:
            pass
        if target is None or target not in fem:
            target = fem[0]
    else:
        if _is_designsphysics(doc):
            return _detect_dsph(doc)
        raise CaseError("No CfdOF, FEM or DesignSPHysics case in the active document")

    if target in cfd:
        return _detect_cfdof(target)
    return _detect_fem(target)


def _detect_cfdof(analysis):
    try:
        from CfdOF import CfdTools
    except ImportError as e:
        raise CaseError("CfdOF analysis found but the CfdOF add-on cannot be imported") from e

    solver = CfdTools.getSolver(analysis)
    mesh = CfdTools.getMeshObject(analysis)
    if solver is None:
        raise CaseError("The CfdOF analysis has no solver object")
    out = CfdTools.getOutputPath(analysis)
    case_dir = os.path.join(out, solver.InputCaseName)
    mesh_dir = os.path.join(out, getattr(mesh, "CaseName", "meshCase")) if mesh else None
    utility = getattr(mesh, "MeshUtility", None) if mesh else None

    warnings = []
    if not os.path.isfile(os.path.join(case_dir, "Allrun")):
        raise CaseError(f"CfdOF case not written yet.\nIn CfdOF open the solver ("
                        f"{solver.Label}) and press 'Write'.\nExpected folder: {case_dir}")
    if not getattr(solver, "Parallel", True):
        warnings.append("Parallel is OFF in the CfdOF solver: the case would run on 1 core. "
                        "Turn 'Parallel' on and write the case again.")
    if mesh_dir and not os.path.isdir(mesh_dir):
        warnings.append("Mesh case not written: in CfdOF open the mesh object and press 'Write mesh case'.")
    if utility == "gmsh" and not _has_polymesh(mesh_dir or ""):
        warnings.append("Gmsh meshes must be generated in FreeCAD before launching (Gmsh is not run on cloudHPC).")
    return Case("cfdof", case_dir, solver.InputCaseName, mesh_dir, utility,
                analysis.Label, warnings, analysis)


# ---------------------------------------------------------------------------
# DesignSPHysics
# ---------------------------------------------------------------------------
DSPH_LIMITS = "Case_Limits"   # object DesignSPHysics adds to every case document


def _is_designsphysics(doc):
    return doc.getObject(DSPH_LIMITS) is not None


def _dsph_case_path(doc):
    """Folder where DesignSPHysics saved the case: from its running instance if
    loaded, otherwise the folder of the saved FreeCAD document (DesignSPHysics
    saves the .FCStd inside the case folder)."""
    import sys
    mod = sys.modules.get("mod.dataobjects.case")
    case_cls = getattr(mod, "Case", None) if mod else None
    if case_cls is not None and hasattr(case_cls, "the"):
        try:
            p = case_cls.the().path
            if p and os.path.isdir(p):
                return p
        except Exception:
            pass
    if doc.FileName:
        return os.path.dirname(doc.FileName)
    return None


def _dsph_defs(d):
    try:
        return sorted(f for f in os.listdir(d) if f.endswith("_Def.xml"))
    except OSError:
        return []


def _detect_dsph(doc):
    d = _dsph_case_path(doc)
    if not d or not _dsph_defs(d):
        raise CaseError("DesignSPHysics case not saved yet.\nIn DesignSPHysics press 'Save' "
                        "(it writes <name>_Def.xml in the case folder), then press Detect.")
    defs = _dsph_defs(d)
    name = defs[0][:-len("_Def.xml")]
    warnings = ["The saved _Def.xml is uploaded: save the case in DesignSPHysics after the "
                "last change. GenCase and DualSPHysics run on cloudHPC (no local run needed)."]
    if len(defs) > 1:
        warnings.append(f"{len(defs)} _Def.xml files in the folder: cloudHPC runs all of them.")
    return Case("dualsphysics", d, name, warnings=warnings)


def _fem_candidates(solver):
    """Folders where FreeCAD may have written the solver input.

    With the default "temporary directory" setting every call of
    femutils.get_pref_working_dir() creates a NEW empty fcfem_* folder, so the
    folder used by the task panel is found by scanning the temp folder instead."""
    import glob
    import tempfile
    dirs = []
    for prop in ("WorkingDirectory", "WorkingDir"):
        v = getattr(solver, prop, "")
        if v:
            dirs.append(v)
    temporary = True
    try:
        from femsolver import settings
        temporary = settings.get_dir_setting() == settings.DirSetting.TEMPORARY
    except Exception:
        pass
    if temporary:
        dirs += glob.glob(os.path.join(tempfile.gettempdir(), "fcfem_*"))
    else:
        try:
            from femtools import femutils
            dirs.append(femutils.get_pref_working_dir(solver))
        except Exception:
            pass
    return [d for d in dirs if d and os.path.isdir(d)]


def _detect_fem(analysis):
    types = {"Fem::SolverCcxTools": "calculix", "Fem::SolverCalculiX": "calculix",
             "Fem::SolverCalculix": "calculix", "Fem::SolverElmer": "elmer"}
    solvers = [o for o in analysis.Group if getattr(getattr(o, "Proxy", None), "Type", None) in types]
    if not solvers:
        raise CaseError(f"Analysis '{analysis.Label}' has no CalculiX or Elmer solver")

    # mesh names: CalculiX writes <MeshObject>.inp, so a temp folder of another
    # document is not picked by mistake
    meshes = {o.Name for o in analysis.Group if hasattr(o, "FemMesh")}
    best = None
    for s in solvers:
        kind = types[s.Proxy.Type]
        for d in _fem_candidates(s):
            try:
                names = os.listdir(d)
            except OSError:
                continue
            if kind == "calculix":
                files = [f for f in names if f.lower().endswith(".inp")]
                if meshes and files and not any(f[:-4] in meshes or f.split("_")[0] in meshes
                                                for f in files):
                    continue
            else:
                files = [f for f in names if f.lower().endswith(".sif")]
            if files:
                mtime = max(os.path.getmtime(os.path.join(d, f)) for f in files)
                if best is None or mtime > best[0]:
                    best = (mtime, kind, d, s)
    if best is None:
        raise CaseError("Solver input not written yet.\nOpen the solver in the FEM workbench and "
                        "write the input file (CalculiX: 'Write .inp file', Elmer: 'Write').")
    _, kind, d, s = best
    name = analysis.Document.Name + "_" + s.Name
    warnings = []
    if kind == "elmer":
        warnings.append("Elmer support on cloudHPC: case.sif and mesh files are uploaded as written by FreeCAD.")
    return Case(kind, d, name, analysis_label=analysis.Label, warnings=warnings, analysis=analysis)


def from_folder(path):
    """Case chosen by hand with 'Browse'."""
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        raise CaseError(f"Folder not found: {path}")
    name = os.path.basename(path.rstrip(os.sep))
    files = os.listdir(path)
    allrun = os.path.join(path, "Allrun")
    if os.path.isdir(os.path.join(path, "system")):
        if os.path.isfile(allrun) and "MESHDIR=" in _read_text(allrun):
            m = re.search(r'^MESHDIR="([^"]*)"', _read_text(allrun), re.M)
            mesh_dir = os.path.normpath(os.path.join(path, m.group(1))) if m else None
            utility = _mesh_utility_from_dir(mesh_dir)
            return Case("cfdof", path, name, mesh_dir, utility)
        return Case("openfoam", path, name)
    defs = _dsph_defs(path)
    if defs or (any(f.endswith(".bi4") for f in files) and any(f.endswith(".xml") for f in files)):
        return Case("dualsphysics", path, defs[0][:-len("_Def.xml")] if defs else name)
    if any(f.lower().endswith(".inp") for f in files):
        return Case("calculix", path, name)
    if any(f.lower().endswith(".sif") for f in files):
        return Case("elmer", path, name)
    raise CaseError("Folder not recognised: expected an OpenFOAM case (system/), a CalculiX .inp, "
                    "an Elmer .sif or a DualSPHysics case (<name>_Def.xml)")


# ---------------------------------------------------------------------------
# CfdOF without a local OpenFOAM
# ---------------------------------------------------------------------------
def cfdof_installed():
    try:
        from CfdOF import CfdTools  # noqa: F401
        return True
    except Exception:
        return False


def designsphysics_installed():
    """DesignSPHysics is a macro add-on: look for its folder in Mod or its macro."""
    import FreeCAD
    for base in (FreeCAD.getUserAppDataDir(), getattr(FreeCAD, "getUserMacroDir", lambda *a: "")(True)):
        if not base:
            continue
        for name in ("Mod/DesignSPHysics", "DesignSPHysics", "DesignSPHysics.FCMacro"):
            if os.path.exists(os.path.join(base, name)):
                return True
    return False


def cfdof_runtime_missing():
    """True when CfdOF is installed but finds no local OpenFOAM: CfdOF then refuses
    to write the mesh case and the case ('OpenFOAM installation path not set')."""
    try:
        from CfdOF import CfdTools
    except Exception:
        return False
    try:
        CfdTools.getFoamRuntime()
        return False
    except Exception:
        return True


def cfdof_setup_cloud_only():
    """Point CfdOF to a placeholder OpenFOAM folder so it can write cases that are
    run on cloudHPC. Nothing is installed: the folder only holds etc/bashrc, which
    CfdOF checks for. Returns the folder."""
    import FreeCAD
    from CfdOF import CfdTools
    base = os.path.join(FreeCAD.getUserAppDataDir(), "cloudHPC", "openfoam-cloud")
    os.makedirs(os.path.join(base, "etc"), exist_ok=True)
    with open(os.path.join(base, "etc", "bashrc"), "w", newline="\n") as f:
        f.write("# Placeholder written by the cloudHPC add-on for FreeCAD.\n"
                "# CfdOF only needs this file to write cases; OpenFOAM runs on cloudHPC.\n")
    with open(os.path.join(base, "README.txt"), "w") as f:
        f.write("Placeholder OpenFOAM folder created by the cloudHPC add-on.\n"
                "CfdOF can write cases with it; they run on cloudHPC, not on this computer.\n"
                "To run OpenFOAM locally, install it and set its path in "
                "Edit > Preferences > CfdOF.\n")
    CfdTools.setFoamDir(base)
    try:
        FreeCAD.saveParameter()   # write user.cfg now: survives a crash of FreeCAD
    except Exception:
        pass
    return base


def _mesh_utility_from_dir(mesh_dir):
    if not mesh_dir or not os.path.isdir(mesh_dir):
        return None
    try:
        txt = _read_text(os.path.join(mesh_dir, "system", "controlDict"))
        m = re.search(r"^\s*application\s+(\w+)\s*;", txt, re.M)
        app = m.group(1) if m else ""
        return {"snappyHexMesh": "snappyHexMesh", "cartesianMesh": "cfMesh", "cfMesh": "cfMesh",
                "gmsh": "gmsh"}.get(app, app or None)
    except OSError:
        return None


def _read_text(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


# ---------------------------------------------------------------------------
# Solver list filtering
# ---------------------------------------------------------------------------
def filter_scripts(case, scripts, mesh_only=False):
    if case.kind in ("cfdof", "openfoam"):
        if mesh_only:
            if case.mesh_utility == "cfMesh":
                return [s for s in scripts if s.lower().startswith("cfmeshcartesian")]
            return [s for s in scripts if s.lower().startswith("snappyhexmesh")]
        out = [s for s in scripts if s.startswith("openFoam-")]
        if case.kind == "openfoam":
            out += [s for s in scripts if s.startswith("foamExtend")]
        return out
    if case.kind == "calculix":
        return [s for s in scripts if s.lower().startswith("calculix")]
    if case.kind == "elmer":
        return [s for s in scripts if s.lower().startswith("elmer")]
    if case.kind == "dualsphysics":
        return [s for s in scripts if s.lower().startswith("dualsphysics")]
    return list(scripts)


def default_script(scripts, last=None):
    """Last used if still offered, otherwise the newest openfoam.com version / last in list."""
    if last and last in scripts:
        return last
    com = [s for s in scripts if re.match(r"openFoam-v\d{4}$", s)]
    if com:
        return max(com, key=lambda s: int(s.split("-v")[1]))
    return scripts[-1] if scripts else None


def check_compat(case, script, mesh_only):
    """Blocking problems (list of strings). Empty list = OK to launch."""
    errs = []
    if case.kind == "cfdof":
        if not case.mesh_dir or not os.path.isdir(case.mesh_dir):
            errs.append("Mesh case folder not found: write the mesh case in CfdOF first.")
        elif not case.mesh_ready():
            if case.mesh_utility == "gmsh":
                errs.append("Gmsh mesh not generated: run the mesher in CfdOF first.")
            elif case.mesh_utility == "cfMesh" and not mesh_only and script and script.startswith("openFoam-of"):
                errs.append("cfMesh is not part of OpenFOAM.org: generate the mesh first "
                            "('Mesh only') or choose an openFoam-vXXXX version.")
    return errs


# ---------------------------------------------------------------------------
# Packaging
# ---------------------------------------------------------------------------
def _excluded(name, patterns):
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def _walk(root, arc_prefix, exclude, skip_time_dirs=False, skip_top=()):
    """Yield (path, arcname) for every file under root, applying excludes."""
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        top = rel == "."
        keep = []
        for d in dirnames:
            if _excluded(d, exclude):
                continue
            if top and d in skip_top:
                continue
            if top and skip_time_dirs and _TIME_DIR.match(d) and d != "0":
                continue
            keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            if _excluded(f, exclude) or (top and f in skip_top):
                continue
            arc = f if top else os.path.join(rel, f)
            yield os.path.join(dirpath, f), _arc(arc_prefix, arc)
        if not filenames and not dirnames and not top:
            yield dirpath, _arc(arc_prefix, rel)  # keep empty dirs (e.g. 0/)


def _arc(prefix, rel):
    rel = rel.replace(os.sep, "/")
    return f"{prefix}/{rel}" if prefix else rel


def portable_script(text, meshdir=None):
    """Make a CfdOF Allrun/Allmesh runnable on cloudHPC: LF endings, cloud OpenFOAM
    environment (no local FOAMDIR), mesh taken from ./meshCase."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r'^FOAMDIR=.*$', 'FOAMDIR=""  # cloudHPC: OpenFOAM environment already loaded',
                  text, flags=re.M)
    if meshdir is not None:
        text = re.sub(r'^MESHDIR=.*$', f'MESHDIR="{meshdir}"  # cloudHPC', text, flags=re.M)
    # GMSH_EXE points to a local executable: never used on the cloud (mesh must be ready)
    return text


ALLRUN_FULL = """#!/bin/bash
# Generated by the cloudHPC add-on for FreeCAD - runs a CfdOF case on cloudHPC
cd "${0%/*}" || exit 1

# 1. Mesh: generated on the cloud with CfdOF's own Allmesh if not uploaded ready
if [ ! -f meshCase/constant/polyMesh/faces ] && [ ! -f meshCase/constant/polyMesh/faces.gz ]
then
    echo "cloudHPC: generating the mesh with CfdOF Allmesh"
    NPROC=$(foamDictionary -entry numberOfSubdomains -value system/decomposeParDict 2>/dev/null)
    if [ -n "$NPROC" ] && [ -f meshCase/system/decomposeParDict ]
    then
        foamDictionary -entry numberOfSubdomains -set "$NPROC" meshCase/system/decomposeParDict > /dev/null
    fi
    ( cd meshCase && bash ./Allmesh ) || { echo "@@@ ERROR: mesh generation failed, see meshCase/log.*"; exit 1; }
fi

# 2. Solver: CfdOF's Allrun (copies the mesh from meshCase, decomposes, runs)
bash ./Allrun.cfdof || { echo "@@@ ERROR: CfdOF Allrun failed, see log.*"; exit 1; }

# 3. Reconstruct the time steps for ParaView / FreeCAD
if [ -d processor0 ]
then
    reconstructPar -newTimes > log.reconstructPar 2>&1 || echo "@@@ WARNING: reconstructPar failed"
fi
"""

ALLRUN_MESH_ONLY = """#!/bin/bash
# Generated by the cloudHPC add-on for FreeCAD - mesh only (CfdOF mesh case)
cd "${0%/*}" || exit 1
bash ./Allmesh || { echo "@@@ ERROR: mesh generation failed, see log.*"; exit 1; }
"""


def build_archive(case, out_path, mesh_only=False, progress=None):
    """Write the upload archive (tar.gz, files at the archive root). Returns a list of notes."""
    notes = []
    entries = []        # (path, arcname)
    generated = {}      # arcname -> text (executable scripts)

    if case.kind == "cfdof":
        skip = ("Allrun", "Allrun.bat", "Allrun.ps1", "Allmesh", "Allmesh.bat", "Allmesh.ps1")
        if mesh_only:
            entries += list(_walk(case.mesh_dir, "", COMMON_EXCLUDE, True, skip))
            generated["Allmesh"] = portable_script(_read_text(os.path.join(case.mesh_dir, "Allmesh")))
            generated["Allrun"] = ALLRUN_MESH_ONLY
            if not os.path.isdir(os.path.join(case.mesh_dir, "0")):
                generated["0/"] = None  # empty 0/ so the folder is seen as an OpenFOAM case
            notes.append("Mesh only: CfdOF Allmesh runs on cloudHPC")
        else:
            entries += list(_walk(case.case_dir, "", COMMON_EXCLUDE, True, skip))
            generated["Allrun.cfdof"] = portable_script(
                _read_text(os.path.join(case.case_dir, "Allrun")), "meshCase")
            generated["Allrun"] = ALLRUN_FULL
            if case.mesh_dir and os.path.isdir(case.mesh_dir):
                entries += list(_walk(case.mesh_dir, "meshCase", COMMON_EXCLUDE, True, skip))
                allmesh = os.path.join(case.mesh_dir, "Allmesh")
                if os.path.isfile(allmesh):
                    generated["meshCase/Allmesh"] = portable_script(_read_text(allmesh))
            notes.append("mesh uploaded ready" if case.mesh_ready() else "mesh generated on cloudHPC")

    elif case.kind == "openfoam":
        entries += list(_walk(case.case_dir, "", COMMON_EXCLUDE, True))

    elif case.kind == "calculix":
        files = list(_walk(case.case_dir, "", COMMON_EXCLUDE + CALCULIX_RESULTS))
        inps = sorted([a for _, a in files if "/" not in a and a.lower().endswith(".inp")])
        main = _calculix_main(case.case_dir, inps)
        # cloudHPC runs the first .inp in alphabetical order: make sure it is the main deck
        if main and len(inps) > 1 and inps[0] != main:
            files = [(p, "00_" + a if a == main else a) for p, a in files]
            notes.append(f"{main} renamed 00_{main} so it is run first")
        entries += files

    elif case.kind == "elmer":
        entries += list(_walk(case.case_dir, "", COMMON_EXCLUDE + ELMER_RESULTS))

    elif case.kind == "dualsphysics":
        entries += list(_walk(case.case_dir, "", COMMON_EXCLUDE + DSPH_EXCLUDE))

    if not entries and not generated:
        raise CaseError("Nothing to upload")

    total = sum(os.path.getsize(p) for p, _ in entries if os.path.isfile(p)) or 1
    done = 0
    with tarfile.open(out_path, "w:gz", compresslevel=6) as tar:
        for path, arc in entries:
            if arc in generated:
                continue
            tar.add(path, arcname=arc, recursive=False)
            if os.path.isfile(path):
                done += os.path.getsize(path)
                if progress:
                    progress(done, total)
        for arc, text in generated.items():
            if text is None:
                info = tarfile.TarInfo(arc.rstrip("/"))
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                info.mtime = int(time.time())
                tar.addfile(info)
                continue
            data = text.encode("utf-8")
            info = tarfile.TarInfo(arc)
            info.size = len(data)
            info.mode = 0o755
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(data))
    return notes


def _calculix_main(d, inps):
    for a in inps:
        try:
            if re.search(r"^\s*\*STEP", _read_text(os.path.join(d, a)), re.M | re.I):
                return a
        except OSError:
            pass
    return inps[0] if inps else None


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------
def result_files(files):
    """Storage entries worth downloading (result archives)."""
    out = []
    for it in files:
        name = it.get("basename") or os.path.basename(it.get("name", ""))
        if not name.endswith(".tar.gz"):
            continue
        if name == "upload.tar.gz" or name.startswith("CloudHPC-massive-files"):
            continue
        out.append(it)
    return out


def safe_extract(archive, dest):
    with tarfile.open(archive, "r:*") as tar:
        dest_abs = os.path.abspath(dest)
        members = []
        for m in tar.getmembers():
            target = os.path.abspath(os.path.join(dest, m.name))
            if not (target == dest_abs or target.startswith(dest_abs + os.sep)):
                continue  # path traversal
            if m.issym() or m.islnk():
                continue
            members.append(m)
        try:
            tar.extractall(dest, members=members, filter="data")
        except TypeError:  # Python < 3.12
            tar.extractall(dest, members=members)


def find_polymesh(root):
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath.replace(os.sep, "/").endswith("constant/polyMesh") and \
                ("faces" in filenames or "faces.gz" in filenames):
            return dirpath
    return None


def find_files(root, pattern):
    hits = []
    for dirpath, _, filenames in os.walk(root):
        hits += [os.path.join(dirpath, f) for f in filenames if fnmatch.fnmatch(f, pattern)]
    return hits


def paraview_file(root):
    """A .foam file ParaView can open: the case root is where system/ and constant/ are."""
    for dirpath, dirnames, _ in os.walk(root):
        if "system" in dirnames and "constant" in dirnames:
            f = os.path.join(dirpath, os.path.basename(dirpath.rstrip(os.sep)) + ".foam")
            if not os.path.exists(f):
                try:
                    open(f, "w").close()
                except OSError:
                    continue
            return f
    hits = sorted(find_files(root, "*.foam"), key=lambda x: x.count(os.sep))
    return hits[0] if hits else None
