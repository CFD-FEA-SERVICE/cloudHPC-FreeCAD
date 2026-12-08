# cloudHPC add-on for FreeCAD

Run your **CfdOF (OpenFOAM)**, **FEM workbench (CalculiX, Elmer)** and
**DesignSPHysics (DualSPHysics)** cases on
[cloudHPC](https://cloudhpc.cloud/) without leaving FreeCAD: the add-on finds the case
you have just written, uploads it, launches it on the machine you choose, follows the
run and downloads the results.

![cloudHPC panel](Resources/screenshot.png)

- One button in the CfdOF toolbar, in the FEM *Solve* toolbar and in the **Tools** menu
- API key stored in your operating system's key store, never in FreeCAD's settings
- Solver list read live from cloudHPC, filtered for your case
- CfdOF cases run with CfdOF's own `Allrun`/`Allmesh`: the mesh can be generated on the cloud
- **Mesh only** option to run just snappyHexMesh / cfMesh on cloudHPC
- **No local OpenFOAM needed**: one click lets CfdOF write cases that run only on cloudHPC
- DesignSPHysics cases run with GenCase + DualSPHysics on cloudHPC GPU machines
- Results downloaded next to your case; CalculiX results loaded back into the analysis

---

## Requirements

| | |
|---|---|
| FreeCAD | 1.0 or newer |
| CfdOF | any recent version (only for OpenFOAM cases). A local OpenFOAM is **not** needed |
| DesignSPHysics | any recent version (only for DualSPHysics cases). Local DualSPHysics binaries are not needed |
| FEM workbench | built into FreeCAD (CalculiX / Elmer solver objects) |
| cloudHPC account | API key from your profile page. No account? [Register](https://cloudhpc.cloud/form-request/): 300 free vCPU hours |
| Python packages | none required: the [cloudHPC Python SDK](https://pypi.org/project/cloudhpc/) is bundled. `keyring` is used when available |

---

## Installation

### A. Manual installation (no repository needed)

1. Find your FreeCAD user folder: in FreeCAD open **View → Panels → Python console** and type

   ```python
   App.getUserAppDataDir()
   ```

   Typical results:

   | OS | Folder |
   |---|---|
   | Windows | `C:\Users\<you>\AppData\Roaming\FreeCAD\` |
   | Linux | `~/.local/share/FreeCAD/` |
   | macOS | `~/Library/Application Support/FreeCAD/` |

   (FreeCAD 1.1 and newer may add a version sub-folder such as `v1-1/`: always use the
   path printed by the command.)

2. Inside that folder open (or create) the `Mod` folder, and inside `Mod` create a
   folder for the add-on, e.g. **`cloudHPC-FreeCAD`** (the name is up to you; the
   Addon Manager uses this one).
3. Unzip the add-on **into that folder** (the zip contains the files directly, not a
   folder), so that you have `Mod/cloudHPC-FreeCAD/package.xml`,
   `Mod/cloudHPC-FreeCAD/InitGui.py`, `Mod/cloudHPC-FreeCAD/cloudhpc_fc/…`.
   On Windows: right-click the zip → *Extract All…* and choose `Mod\cloudHPC-FreeCAD`
   as destination.
4. Restart FreeCAD.
5. Check: the **Tools** menu now has **Run on cloudHPC**.

Linux example:

```bash
cd ~/.local/share/FreeCAD/Mod
mkdir -p cloudHPC-FreeCAD
unzip -o ~/Downloads/cloudHPC-FreeCAD-0.2.0.zip -d cloudHPC-FreeCAD
ls cloudHPC-FreeCAD/package.xml
```

To update, delete the content of the folder and unzip the new version there.

Or clone the repository straight into `Mod` (the repository root is the add-on folder):

```bash
cd ~/.local/share/FreeCAD/Mod
git clone https://github.com/CFD-FEA-SERVICE/cloudHPC-FreeCAD.git
```

and update it later with `git -C cloudHPC-FreeCAD pull`.

### B. From a Git repository with the Addon Manager

1. **Edit → Preferences → Addon Manager → Custom repositories → +**
2. Repository URL: `https://github.com/CFD-FEA-SERVICE/cloudHPC-FreeCAD`,
   branch: `master`. Press **OK**.
3. **Tools → Addon manager**, search **cloudHPC**, press **Install**.
4. Restart FreeCAD. Updates appear in the Addon Manager like any other add-on.

The Addon Manager offers to install the optional Python package `keyring`; you can accept or skip it.

### Uninstall

Delete the add-on folder in `Mod` (or use **Uninstall** in the Addon Manager).
Press the **x** next to the API key field first if you also want the stored key removed.

---

## Using it

### 1. API key

Open the panel (**Run on cloudHPC** button or **Tools → Run on cloudHPC**), paste your
API key and press **Save**. A green dot means the key works; the panel shows where it was stored.

| OS | Where the key is stored |
|---|---|
| Windows | Windows Credential Manager (with `keyring`) or DPAPI, encrypted for your Windows user |
| macOS | Keychain |
| Linux | Secret Service (GNOME Keyring / KWallet) through `keyring` or `secret-tool` |

If no key store is available (e.g. a Linux machine without a desktop keyring) the key is
saved in a file readable only by your user and the panel says so.

If you already use `cloudHPCexec` or the Python SDK, the panel finds the key saved in
`~/.cfscloudhpc/apikey` and offers it: press **Save** to use it. Otherwise the add-on
only uses the key typed in the panel (never `CLOUDHPC_API_KEY`).

Your API key is on your **profile page** at <https://cloud.cfdfeaservice.it/>. If API
access is not enabled on your account, ask support from the chat or at support@cloudhpc.cloud.

### 2. Case

The panel detects the case when it opens; press **Detect** again after writing or saving
the case. The add-on looks for, in this order: the analysis selected in the tree,
the analysis of the active workbench, any CfdOF or FEM analysis in the document, a
DesignSPHysics case.

| Workbench | What you must do first | What is uploaded |
|---|---|---|
| CfdOF | Write the mesh case (**Write mesh case**) and the solver case (**Write**) | solver case + mesh case |
| FEM - CalculiX | **Write .inp file** | the `.inp` and its include files |
| FEM - Elmer | **Write** in the Elmer solver dialog | `case.sif` and the mesh files |
| DesignSPHysics | **Save** the case in DesignSPHysics | the case folder: `<name>_Def.xml`, STL/geometry files (not `<name>_out` nor the `.FCStd`) |

**Browse…** lets you pick any case folder by hand (a CfdOF case, a plain OpenFOAM case,
a folder with a CalculiX `.inp`, an Elmer `.sif` or a DualSPHysics `<name>_Def.xml`).

**CfdOF without OpenFOAM on your computer.** CfdOF refuses to write a case when it finds
no local OpenFOAM. The panel then shows **Set up CfdOF for cloud runs**: it points CfdOF
to a placeholder folder (nothing is installed) so that **Write mesh case** and **Write**
work. Do not press *Run mesher* / *Run* in CfdOF: run on cloudHPC instead. If you later
install OpenFOAM, set its path in *Edit → Preferences → CfdOF*.

**Storage folder** is the folder name on the cloudHPC storage. It is prefilled with
case name + date and may contain sub-folders, e.g. `projects/duct_v2`. Launching again in the **same** folder resumes the run (OpenFOAM
continues from the latest time).

### 3. Solver and resources

- **Solver** lists only what fits the case: `openFoam-*` for CfdOF, `calculiX-*` for
  CalculiX, `elmerSolver-*` for Elmer, `DualSPHysics-*` for DesignSPHysics. Your last
  choice is remembered.
- **vCPU / RAM type**: for OpenFOAM only `highcore` and `hypercore` are offered (one MPI
  process per physical core); `numberOfSubdomains` is set automatically by cloudHPC.
  For CalculiX and Elmer start with `highcpu` and move to `standard` / `highmem` only
  after a memory error. For DualSPHysics the GPU instance (`basegpu`) is offered first:
  it is many times faster than CPU. See the [scalability guide](https://docs.cloudhpc.cloud/scalability/).
- **Regular instance**: leave it off to use cheaper spot machines. cloudHPC resumes
  OpenFOAM runs automatically if a spot machine is preempted.

Press **Launch on cloudHPC**, check the summary and confirm. The run is billed to your
cloudHPC account.

### 4. Following the run and results

- The status is refreshed every 2 minutes (**Refresh** to update now). **Open on
  cloudHPC** shows the run in the web platform with logs and remote desktop.
- **Stop** sends a soft stop: the solver writes its results and ends.
- **Download results** downloads the result archives and extracts them into a folder
  next to your case, called `<case>_cloudHPC_<ID>`:
  - **OpenFOAM**: open the `.foam` file with ParaView;
  - **CalculiX**: the `.frd` results are loaded into the FEM analysis;
  - **DualSPHysics**: `<name>_out/` with the particle VTK files (`particles/PartFluid_*.vtk`)
    for ParaView;
  - **Mesh only**: the add-on offers to copy the mesh into the CfdOF mesh case, so the
    next launch (or a local run) uses it.

### 5. Companion add-ons

The bottom of the panel shows whether **CfdOF** and **DesignSPHysics** are installed.
When one is missing, **Install CfdOF** / **Install DesignSPHysics** opens the Addon
Manager: search the name, press *Install* and restart FreeCAD. Only the FreeCAD add-on
is installed, no solver: OpenFOAM and DualSPHysics run on cloudHPC. DesignSPHysics
requires FreeCAD 1.1.1 or newer.

Files on the cloudHPC storage are deleted after 60 days: download what you need.
The last simulation is remembered when you restart FreeCAD.

---

## How CfdOF cases run on cloudHPC

CfdOF writes two folders in its output directory: the solver case (with `Allrun`) and
the mesh case `meshCase` (with `Allmesh`). The add-on uploads:

```
<storage folder>/
├── 0/  constant/  system/      CfdOF solver case
├── Allrun.cfdof                CfdOF's Allrun (local OpenFOAM path removed, mesh taken from ./meshCase)
├── meshCase/                   CfdOF mesh case (its Allmesh made portable)
└── Allrun                      wrapper written by the add-on
```

cloudHPC runs `Allrun` instead of its standard sequence, after adapting
`system/decomposeParDict` to the physical cores. The wrapper:

1. if `meshCase/constant/polyMesh` is missing, runs CfdOF's `Allmesh` on the cloud
   (blockMesh + snappyHexMesh or cfMesh, in parallel when *Parallel meshing* is on in CfdOF);
2. runs CfdOF's `Allrun`: copy of the mesh, createPatch, setFields, potentialFoam,
   decomposePar and the solver, exactly as CfdOF would run them locally;
3. reconstructs the time steps for ParaView.

**Mesh only** uploads only the mesh case and runs `Allmesh`. The solver list then shows
`snappyHexMesh-*` (or `cfMeshCartesian-*` when the CfdOF mesher is cfMesh).

Notes:

- Turn **Parallel** on in the CfdOF solver object: with Parallel off CfdOF writes an
  `Allrun` that uses one core only. The panel warns you.
- **Gmsh** is not run on cloudHPC: generate a Gmsh mesh in FreeCAD first, then launch.
- **cfMesh** is not part of OpenFOAM.org: with an `openFoam-ofXX` solver the mesh must
  already exist (use *Mesh only* first or an `openFoam-vXXXX` version).

---

## Troubleshooting

| Problem | Solution |
|---|---|
| "installed twice" warning in the Report view | Two copies of the add-on are in `Mod` (e.g. an old `cloudHPC` and `cloudHPC-FreeCAD`): delete one and restart |
| No button after installing | Check that `package.xml` and `InitGui.py` are directly in the add-on folder, e.g. `Mod/cloudHPC-FreeCAD/InitGui.py` (not one level deeper), and restart. FreeCAD 0.21 and older: run `import cloudhpc_fc; cloudhpc_fc.show()` in the Python console |
| "API key not accepted" | Copy the key again from your profile; API access may need to be enabled by support |
| "CfdOF case not written yet" | In CfdOF write the mesh case and the case, then press **Detect** |
| CfdOF: "OpenFOAM installation path not set" | Press **Set up CfdOF for cloud runs** in the panel, then write the case again |
| "DesignSPHysics case not saved yet" | Press **Save** in DesignSPHysics, then **Detect** |
| "cloudHPC server error (HTTP 5xx)" | Temporary problem on the cloudHPC side: nothing was started or billed, try again in a few minutes |
| "Looking for result archives…" takes long | The first storage query after an upload can take up to a minute |
| Run ends in Error | **Download results** and read the `log.*` files, or open the run on cloudHPC |
| Too many requests | Free accounts have 100 API calls/hour; the panel uses about 30/hour while a run is active |
| Company proxy | The add-on uses the system proxy settings (`HTTPS_PROXY`) |

Advanced: the environment variable `CLOUDHPC_BASEURL` points the add-on to another
cloudHPC server.

Bugs and requests: <https://github.com/CFD-FEA-SERVICE/cloudHPC-FreeCAD/issues>

---

## Under the hood: the cloudHPC Python SDK

All API calls (catalogue, upload, launch, status, stop, results, download) go through
the [cloudHPC Python SDK](https://github.com/CFD-FEA-SERVICE/cloudHPC-pythonSDK)
(`cloudhpc` on PyPI, MIT). A copy is bundled in `cloudhpc_fc/_vendor/`, so nothing has
to be installed. If a newer SDK is installed in FreeCAD's Python
(`pip install -U cloudhpc`), the add-on uses that one instead. The SDK also gives the
add-on retries on rate limits, clear messages for server errors and firewall blocks,
and fast access to storage folders by path.

The server can be changed with `CLOUDHPC_API_URL` (or `CLOUDHPC_BASEURL`), e.g. for a
staging platform.

## Files

```
cloudHPC-FreeCAD/          repository root = add-on folder
├── package.xml            add-on metadata (Addon Manager)
├── Init.py                empty (no console part)
├── InitGui.py             command + toolbar/menu entries
├── cloudhpc_fc/
│   ├── api.py             thin layer over the cloudHPC Python SDK
│   ├── _vendor/cloudhpc/  bundled cloudHPC Python SDK (MIT, see _vendor/README.md)
│   ├── cases.py           case detection, upload archive, result handling
│   ├── panel.py           Qt dock panel
│   └── secrets_store.py   API key storage in the OS key store
└── Resources/icons/cloudhpc.svg
```

## License

GPL-3.0-or-later - © CFD FEA SERVICE SRL, San Bonifacio (VR), Italy.
Repository: <https://github.com/CFD-FEA-SERVICE/cloudHPC-FreeCAD> ·
Support: support@cloudhpc.cloud · Documentation: <https://docs.cloudhpc.cloud/>
