# SPDX-License-Identifier: GPL-3.0-or-later
# cloudHPC add-on for FreeCAD - dock panel

import os
import shutil
import tempfile
import threading
import webbrowser

import FreeCAD
import FreeCADGui
from PySide import QtCore, QtGui

from . import api, cases, secrets_store

PARAMS = "User parameter:BaseApp/Preferences/Mod/cloudHPC"
POLL_MS = 120 * 1000          # status refresh: 30 calls/hour, fine on free accounts (100/hour)
ICON = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Resources", "icons", "cloudhpc.svg")
MPI_RAM = ("highcore", "hypercore")   # OpenFOAM: physical cores only
BACKGROUND = ("status", "options")    # short calls that can run while another task runs

_panel = None


def show():
    """Open (or raise) the cloudHPC dock panel."""
    global _panel
    mw = FreeCADGui.getMainWindow()
    if _panel is None:
        _panel = CloudHPCDock(mw)
        mw.addDockWidget(QtCore.Qt.RightDockWidgetArea, _panel)
    _panel.show()
    _panel.raise_()
    _panel.detect_case()


def _params():
    return FreeCAD.ParamGet(PARAMS)


def physical_cores(vcpu, ram):
    return vcpu if ram in ("highcore", "hypercore") else max(1, vcpu // 2)


class Bridge(QtCore.QObject):
    """Signals used by worker threads to talk to the GUI thread."""
    progress = QtCore.Signal(str, int)     # message, percent (-1 = busy)
    done = QtCore.Signal(str, object)      # task name, result
    failed = QtCore.Signal(str, str)       # task name, error


class CloudHPCDock(QtGui.QDockWidget):
    def __init__(self, parent=None):
        super().__init__("cloudHPC", parent)
        self.setObjectName("cloudHPCDock")
        self.case = None
        self.scripts = []
        self.cpus = []
        self.rams = []
        self.busy = False
        self.sim_id = _params().GetString("LastSimId", "")
        self.sim_folder = _params().GetString("LastFolder", "")
        self.sim_case_dir = _params().GetString("LastCaseDir", "")
        self.sim_mesh_only = _params().GetBool("LastMeshOnly", False)
        self.sim_kind = _params().GetString("LastKind", "")
        self.last_status = None
        self._pending = {}

        self.bridge = Bridge()
        self.bridge.progress.connect(self._on_progress)
        self.bridge.done.connect(self._on_done)
        self.bridge.failed.connect(self._on_failed)

        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.refresh_status)

        self._build_ui()
        key = secrets_store.load()
        if key:
            self.key_edit.setText(key)
            self.load_options()
        else:
            self._set_key_state(None, "Insert your API key")
        if self.sim_id:
            self._show_sim()
            self.refresh_status()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        w = QtGui.QWidget()
        lay = QtGui.QVBoxLayout(w)

        # Account -------------------------------------------------------------
        g = QtGui.QGroupBox("Account")
        gl = QtGui.QGridLayout(g)
        self.key_edit = QtGui.QLineEdit()
        self.key_edit.setEchoMode(QtGui.QLineEdit.Password)
        self.key_edit.setPlaceholderText("cloudHPC API key")
        btn_save = QtGui.QPushButton("Save")
        btn_save.clicked.connect(self.save_key)
        btn_del = QtGui.QToolButton()
        btn_del.setText("x")
        btn_del.setToolTip("Remove the stored API key from this computer")
        btn_del.clicked.connect(self.delete_key)
        gl.addWidget(QtGui.QLabel("API key"), 0, 0)
        gl.addWidget(self.key_edit, 0, 1)
        gl.addWidget(btn_save, 0, 2)
        gl.addWidget(btn_del, 0, 3)
        links = QtGui.QLabel(
            f'No API key? <a href="{api.SIGNUP_URL}">Register</a> (300 free vCPU hours) · '
            f'<a href="{api.PROFILE_URL}">Find your key</a> in your profile')
        links.setOpenExternalLinks(True)
        links.setWordWrap(True)
        gl.addWidget(links, 1, 0, 1, 4)
        self.key_state = QtGui.QLabel()
        self.key_state.setWordWrap(True)
        gl.addWidget(self.key_state, 2, 0, 1, 4)
        lay.addWidget(g)

        # Case ----------------------------------------------------------------
        g = QtGui.QGroupBox("Case")
        gl = QtGui.QGridLayout(g)
        self.case_label = QtGui.QLabel("No case detected")
        self.case_label.setWordWrap(True)
        self.case_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        btn_detect = QtGui.QPushButton("Detect")
        btn_detect.setToolTip("Find the case written by CfdOF or by the FEM workbench")
        btn_detect.clicked.connect(self.detect_case)
        btn_browse = QtGui.QPushButton("Browse…")
        btn_browse.clicked.connect(self.browse_case)
        gl.addWidget(self.case_label, 0, 0, 1, 3)
        gl.addWidget(btn_detect, 1, 1)
        gl.addWidget(btn_browse, 1, 2)
        self.mesh_only = QtGui.QCheckBox("Mesh only (snappyHexMesh / cfMesh)")
        self.mesh_only.toggled.connect(self._fill_scripts)
        gl.addWidget(self.mesh_only, 2, 0, 1, 3)
        gl.addWidget(QtGui.QLabel("Storage folder"), 3, 0)
        self.folder_edit = QtGui.QLineEdit()
        self.folder_edit.setToolTip("Folder on the cloudHPC storage. Launching again in the same "
                                    "folder resumes the run.")
        gl.addWidget(self.folder_edit, 3, 1, 1, 2)
        self.warn_label = QtGui.QLabel()
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet("color: #b06000;")
        gl.addWidget(self.warn_label, 4, 0, 1, 3)
        self.cfdof_btn = QtGui.QPushButton("Set up CfdOF for cloud runs")
        self.cfdof_btn.setToolTip("No OpenFOAM on this computer: let CfdOF write cases "
                                  "that run on cloudHPC")
        self.cfdof_btn.clicked.connect(self.setup_cfdof)
        self.cfdof_btn.hide()
        gl.addWidget(self.cfdof_btn, 5, 0, 1, 3)
        lay.addWidget(g)

        # Run -----------------------------------------------------------------
        g = QtGui.QGroupBox("Solver and resources")
        gl = QtGui.QGridLayout(g)
        self.script_combo = QtGui.QComboBox()
        self.cpu_combo = QtGui.QComboBox()
        self.ram_combo = QtGui.QComboBox()
        for c in (self.cpu_combo, self.ram_combo):
            c.currentIndexChanged.connect(self._update_cores)
        self.cores_label = QtGui.QLabel()
        self.cores_label.setStyleSheet("color: gray;")
        self.cores_label.setWordWrap(True)
        self.regular = QtGui.QCheckBox("Regular instance (not spot/preemptible)")
        self.regular.setToolTip("Spot instances are cheaper; cloudHPC resumes OpenFOAM runs "
                                "automatically if the machine is preempted.")
        gl.addWidget(QtGui.QLabel("Solver"), 0, 0)
        gl.addWidget(self.script_combo, 0, 1)
        gl.addWidget(QtGui.QLabel("vCPU"), 1, 0)
        gl.addWidget(self.cpu_combo, 1, 1)
        gl.addWidget(QtGui.QLabel("RAM type"), 2, 0)
        gl.addWidget(self.ram_combo, 2, 1)
        gl.addWidget(self.cores_label, 3, 0, 1, 2)
        gl.addWidget(self.regular, 4, 0, 1, 2)
        self.launch_btn = QtGui.QPushButton("Launch on cloudHPC")
        self.launch_btn.setIcon(QtGui.QIcon(ICON))
        f = self.launch_btn.font()
        f.setBold(True)
        self.launch_btn.setFont(f)
        self.launch_btn.setMinimumHeight(32)
        self.launch_btn.clicked.connect(self.launch)
        gl.addWidget(self.launch_btn, 5, 0, 1, 2)
        lay.addWidget(g)

        # Simulation ------------------------------------------------------------
        g = QtGui.QGroupBox("Simulation")
        gl = QtGui.QGridLayout(g)
        self.sim_label = QtGui.QLabel("No simulation launched from FreeCAD yet")
        self.sim_label.setWordWrap(True)
        self.sim_label.setOpenExternalLinks(True)
        self.progress = QtGui.QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        self.progress.hide()
        self.status_label = QtGui.QLabel()
        self.status_label.setWordWrap(True)
        self.refresh_btn = QtGui.QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_status)
        self.stop_btn = QtGui.QPushButton("Stop")
        self.stop_btn.setToolTip("Soft stop: the solver writes its results and ends")
        self.stop_btn.clicked.connect(self.stop)
        self.download_btn = QtGui.QPushButton("Download results")
        self.download_btn.clicked.connect(self.download)
        gl.addWidget(self.sim_label, 0, 0, 1, 3)
        gl.addWidget(self.progress, 1, 0, 1, 3)
        gl.addWidget(self.status_label, 2, 0, 1, 3)
        gl.addWidget(self.refresh_btn, 3, 0)
        gl.addWidget(self.stop_btn, 3, 1)
        gl.addWidget(self.download_btn, 3, 2)
        lay.addWidget(g)

        # Companion add-ons ---------------------------------------------------------
        g = QtGui.QGroupBox("Companion add-ons")
        gl = QtGui.QGridLayout(g)
        self.companion = {}
        for row, (key, label, what) in enumerate((
                ("CfdOF", "CfdOF", "OpenFOAM cases"),
                ("DesignSPHysics", "DesignSPHysics", "DualSPHysics cases"))):
            state = QtGui.QLabel()
            btn = QtGui.QPushButton(f"Install {label}")
            btn.setToolTip(f"Opens the Addon Manager: search '{label}' and press Install ({what})")
            btn.clicked.connect(lambda _=False, n=label: self.install_companion(n))
            gl.addWidget(state, row, 0)
            gl.addWidget(btn, row, 1)
            self.companion[key] = (state, btn, what)
        self.companion_box = g
        lay.addWidget(g)
        self._check_companions()

        lay.addStretch(1)
        foot = QtGui.QLabel(f'<a href="{api.DOCS_URL}">cloudHPC documentation</a>')
        foot.setOpenExternalLinks(True)
        lay.addWidget(foot)

        scroll = QtGui.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(w)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        for combo in (self.script_combo, self.cpu_combo, self.ram_combo):
            combo.setSizeAdjustPolicy(QtGui.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        self.setMinimumWidth(380)
        self.setWidget(scroll)
        self._update_sim_buttons()

    # ------------------------------------------------------------- helpers
    def _client(self):
        return api.CloudHPC(self.key_edit.text())

    def _run(self, name, func):
        """Run func in a worker thread; result goes to _on_done(name, result)."""
        background = name in BACKGROUND
        if self.busy and not background:
            QtGui.QMessageBox.information(self, "cloudHPC", "Another operation is in progress.")
            return
        if not background:
            self.busy = True
            self.launch_btn.setEnabled(False)
            self.download_btn.setEnabled(False)

        def worker():
            try:
                res = func()
            except Exception as e:  # noqa: BLE001 - shown to the user
                self.bridge.failed.emit(name, str(e))
                return
            self.bridge.done.emit(name, res)

        threading.Thread(target=worker, daemon=True).start()

    def _report(self, msg, pct=-1):
        self.bridge.progress.emit(msg, pct)

    def _pct_cb(self, label):
        last = {"p": -2}

        def cb(done, total):
            p = int(100 * done / total) if total else -1
            if p != last["p"]:
                last["p"] = p
                self._report(f"{label} {done / 1e6:.1f} / {total / 1e6:.1f} MB", p)
        return cb

    def _on_progress(self, msg, pct):
        self.status_label.setText(msg)
        if pct < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(pct)
        self.progress.show()

    def _idle(self):
        self.busy = False
        self.progress.hide()
        self.launch_btn.setEnabled(True)
        self._update_sim_buttons()

    def _set_key_state(self, ok, text):
        color = {True: "#2e9d3a", False: "#c0392b", None: "#888888"}[ok]
        self.key_state.setText(f'<span style="color:{color}; font-size:14px;">●</span> {text}')

    # ------------------------------------------------------------- API key
    def save_key(self):
        key = self.key_edit.text().strip()
        if not key:
            return
        self.load_options(save=True)

    def delete_key(self):
        secrets_store.delete()
        self.key_edit.clear()
        self._set_key_state(None, "API key removed from this computer")

    def load_options(self, save=False):
        key = self.key_edit.text().strip()
        if not key:
            return
        self._set_key_state(None, "Checking API key…")
        client = self._client()

        def job():
            opts = (client.cpu_options(), client.ram_options(), client.script_options())
            where = secrets_store.save(key) if save else None
            return opts + (where,)
        self._run("options", job)

    # ---------------------------------------------------------------- case
    def detect_case(self):
        try:
            self._set_case(cases.detect())
        except cases.CaseError as e:
            self.case = None
            self.case_label.setText(str(e))
            self.warn_label.clear()
            self._fill_scripts()
        except Exception as e:  # noqa: BLE001
            self.case_label.setText(f"Detection failed: {e}")
        self._check_cfdof()

    def _check_cfdof(self):
        """Offer the CfdOF set-up when CfdOF is used and no local OpenFOAM exists."""
        show = False
        try:
            doc = FreeCAD.ActiveDocument
            uses_cfdof = doc is not None and any(
                getattr(getattr(o, "Proxy", None), "Type", None) == "CfdAnalysis" for o in doc.Objects)
            show = uses_cfdof and cases.cfdof_runtime_missing()
        except Exception:
            pass
        self.cfdof_btn.setVisible(show)
        if show:
            self.warn_label.setText("⚠ CfdOF finds no OpenFOAM on this computer, so it cannot write "
                                    "the case. Press the button below: CfdOF will write cases "
                                    "that run on cloudHPC.")
            self.warn_label.show()

    def _check_companions(self):
        have = {"CfdOF": cases.cfdof_installed()}
        try:
            have["DesignSPHysics"] = cases.designsphysics_installed()
        except Exception:
            have["DesignSPHysics"] = False
        try:
            ver = tuple(int(x) for x in FreeCAD.Version()[:3])
        except Exception:
            ver = (99, 0, 0)
        for key, (state, btn, what) in self.companion.items():
            ok = have.get(key, False)
            txt = f"✔ {key}" if ok else f"{key} not installed ({what})"
            if key == "DesignSPHysics" and not ok and ver < (1, 1, 1):
                txt += " – needs FreeCAD 1.1.1 or newer"
            state.setText(txt)
            state.setWordWrap(True)
            state.setStyleSheet("color: #2e9d3a;" if ok else "color: gray;")
            btn.setVisible(not ok)

    def install_companion(self, name):
        QtGui.QMessageBox.information(
            self, "cloudHPC",
            f"The Addon Manager opens now.\n\nSearch '{name}', select it and press Install, "
            "then restart FreeCAD.\n\nNo local solver is needed: the cases run on cloudHPC.")
        try:
            FreeCADGui.runCommand("Std_AddonMgr")
        except Exception as e:  # noqa: BLE001
            QtGui.QMessageBox.warning(self, "cloudHPC", f"Addon Manager not available: {e}")

    def setup_cfdof(self):
        try:
            path = cases.cfdof_setup_cloud_only()
        except Exception as e:  # noqa: BLE001
            QtGui.QMessageBox.critical(self, "cloudHPC", f"CfdOF set-up failed: {e}")
            return
        self.cfdof_btn.hide()
        self.warn_label.clear()
        QtGui.QMessageBox.information(
            self, "cloudHPC",
            "CfdOF can now write cases for cloudHPC.\n\n"
            "Write the mesh case and the case in CfdOF (do not run them locally), "
            f"then press Detect.\n\nPlaceholder folder: {path}")

    def browse_case(self):
        start = self.case.case_dir if self.case else os.path.expanduser("~")
        d = QtGui.QFileDialog.getExistingDirectory(self, "Case folder", start)
        if not d:
            return
        try:
            self._set_case(cases.from_folder(d))
        except cases.CaseError as e:
            QtGui.QMessageBox.warning(self, "cloudHPC", str(e))

    def _set_case(self, case):
        self.case = case
        self.case_label.setText(case.describe())
        self.warn_label.setText("\n".join("⚠ " + w for w in case.warnings))
        self.warn_label.setVisible(bool(case.warnings))
        self.mesh_only.blockSignals(True)
        self.mesh_only.setChecked(False)
        self.mesh_only.setEnabled(bool(case.mesh_only_possible()))
        self.mesh_only.blockSignals(False)
        self.folder_edit.setText(cases.default_folder(case))
        self._fill_scripts()
        self._fill_ram()

    def _fill_scripts(self, *_):
        self.script_combo.clear()
        if not self.scripts:
            return
        if self.case is None:
            # no case yet: the list is filtered once the case is detected
            self.script_combo.setPlaceholderText("Detect a case first") \
                if hasattr(self.script_combo, "setPlaceholderText") else None
            return
        lst = cases.filter_scripts(self.case, self.scripts, self.mesh_only.isChecked())
        self.script_combo.addItems(lst)
        key = "LastScript_" + self.case.kind + ("_mesh" if self.mesh_only.isChecked() else "")
        dflt = cases.default_script(lst, _params().GetString(key, ""))
        if dflt:
            self.script_combo.setCurrentText(dflt)

    def _fill_ram(self):
        cur = self.ram_combo.currentText()
        self.ram_combo.clear()
        rams = [r for r in self.rams if r != "basegpu"]
        if self.case and self.case.kind in ("cfdof", "openfoam"):
            rams = [r for r in rams if r in MPI_RAM] or rams
            dflt = "highcore"
        elif self.case and self.case.kind == "dualsphysics":
            # DualSPHysics is many times faster on GPU: GPU instance first
            rams = [r for r in self.rams if r == "basegpu"] + rams
            dflt = rams[0] if rams else "highcpu"
        else:
            dflt = "highcpu"
        self.ram_combo.addItems(rams)
        self.ram_combo.setCurrentText(cur if cur in rams else dflt)

    def _update_cores(self, *_):
        try:
            vcpu = int(self.cpu_combo.currentText())
        except ValueError:
            self.cores_label.clear()
            return
        ram = self.ram_combo.currentText()
        if ram == "basegpu":
            self.cores_label.setText("GPU instance: one DualSPHysics case per GPU")
            return
        cores = physical_cores(vcpu, ram)
        txt = f"{cores} physical cores"
        if self.case and self.case.kind in ("cfdof", "openfoam"):
            txt += f" → {cores} MPI processes (numberOfSubdomains set automatically)"
        self.cores_label.setText(txt)

    # -------------------------------------------------------------- launch
    def launch(self):
        if not self.key_edit.text().strip():
            QtGui.QMessageBox.warning(self, "cloudHPC", "Insert and save your API key first.")
            return
        if self.case is None:
            self.detect_case()
            if self.case is None:
                return
        script = self.script_combo.currentText()
        if not script:
            QtGui.QMessageBox.warning(self, "cloudHPC", "No solver available for this case.")
            return
        mesh_only = self.mesh_only.isChecked()
        errs = cases.check_compat(self.case, script, mesh_only)
        if errs:
            QtGui.QMessageBox.warning(self, "cloudHPC", "\n\n".join(errs))
            return
        folder = cases.sanitize_folder(self.folder_edit.text() or cases.default_folder(self.case))
        self.folder_edit.setText(folder)
        cpu = int(self.cpu_combo.currentText())
        ram = self.ram_combo.currentText()
        regular = self.regular.isChecked()

        summary = (f"Case: {self.case.case_dir}\n"
                   f"Storage folder: {folder}\n"
                   f"Solver: {script}{'  (mesh only)' if mesh_only else ''}\n"
                   f"Machine: {cpu} vCPU {ram} "
                   f"({'GPU' if ram == 'basegpu' else str(physical_cores(cpu, ram)) + ' physical cores'}), "
                   f"{'regular' if regular else 'spot'} instance\n\n"
                   "The run is billed to your cloudHPC account. Launch?")
        if QtGui.QMessageBox.question(self, "Launch on cloudHPC", summary,
                                      QtGui.QMessageBox.Yes | QtGui.QMessageBox.No) != QtGui.QMessageBox.Yes:
            return

        p = _params()
        p.SetString("LastScript_" + self.case.kind + ("_mesh" if mesh_only else ""), script)
        case = self.case
        client = self._client()

        def job():
            tmp = tempfile.mkdtemp(prefix="cloudhpc-")
            try:
                archive = os.path.join(tmp, api.UPLOAD_NAME)
                self._report("Compressing the case…", 0)
                notes = cases.build_archive(case, archive, mesh_only, self._pct_cb("Compressing"))
                client.upload(archive, folder, api.UPLOAD_NAME, self._pct_cb("Uploading"))
                self._report(f"Launching {script}…", -1)
                sim_id = client.add_simulation(cpu, ram, script, folder, regular)
                return sim_id, notes
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

        self._pending = dict(folder=folder, case_dir=case.case_dir, mesh_only=mesh_only, kind=case.kind)
        self._run("launch", job)

    # -------------------------------------------------------------- status
    def _show_sim(self):
        if not self.sim_id:
            return
        url = api.simulation_page(self.sim_id)
        self.sim_label.setText(f'ID <b>{self.sim_id}</b> · folder <b>{self.sim_folder}</b> · '
                               f'<a href="{url}">open on cloudHPC</a>')

    def _update_sim_buttons(self):
        has = bool(self.sim_id)
        self.refresh_btn.setEnabled(has)
        self.stop_btn.setEnabled(has and self.last_status in api.ACTIVE_STATUS)
        self.download_btn.setEnabled(has and not self.busy and self.last_status not in api.ACTIVE_STATUS)

    def refresh_status(self):
        if not self.sim_id or not self.key_edit.text().strip():
            return
        client = self._client()
        sim_id = self.sim_id
        self._run("status", lambda: client.simulation(sim_id))

    def stop(self):
        if QtGui.QMessageBox.question(
                self, "cloudHPC", f"Stop simulation {self.sim_id}?\nThe solver writes the current "
                "results and ends (soft stop).",
                QtGui.QMessageBox.Yes | QtGui.QMessageBox.No) != QtGui.QMessageBox.Yes:
            return
        client = self._client()
        sim_id = self.sim_id
        self._run("stop", lambda: client.stop(sim_id, soft=True))

    # ------------------------------------------------------------ download
    def download(self):
        if not self.sim_folder:
            return
        base = self.sim_case_dir.rstrip(os.sep) if self.sim_case_dir else os.path.expanduser("~")
        dest = f"{base}_cloudHPC_{self.sim_id}"
        client = self._client()
        folder = self.sim_folder

        def job():
            self._report("Looking for result archives… (the first storage query can take up to a minute)", -1)
            fid = client.folder_id(folder)
            files = cases.result_files(client.folder_files(fid))
            if not files:
                raise api.APIError("No result archive in the storage folder yet")
            os.makedirs(dest, exist_ok=True)
            for it in files:
                name = it.get("basename") or os.path.basename(it.get("name", ""))
                url = client.download_url(it["id"])
                local = os.path.join(dest, name)
                client.download(url, local, self._pct_cb(f"Downloading {name}"))
                self._report(f"Extracting {name}…", -1)
                cases.safe_extract(local, dest)
                os.remove(local)
            return dest
        self._run("download", job)

    # --------------------------------------------------------- callbacks
    def _on_done(self, name, res):
        if name not in BACKGROUND:
            self._idle()

        if name == "options":
            self.cpus, self.rams, self.scripts, where = res
            self.cpu_combo.clear()
            self.cpu_combo.addItems([str(c) for c in self.cpus])
            self.cpu_combo.setCurrentText("16" if 16 in self.cpus else str(self.cpus[0]))
            self._fill_ram()
            self._fill_scripts()
            self._update_cores()
            txt = "API key OK"
            if where:
                txt += f" - saved in: {where}"
            self._set_key_state(True, txt)

        elif name == "launch":
            sim_id, notes = res
            p = _params()
            self.sim_id = str(sim_id)
            self.sim_folder = self._pending["folder"]
            self.sim_case_dir = self._pending["case_dir"]
            self.sim_mesh_only = self._pending["mesh_only"]
            self.sim_kind = self._pending["kind"]
            p.SetString("LastSimId", self.sim_id)
            p.SetString("LastFolder", self.sim_folder)
            p.SetString("LastCaseDir", self.sim_case_dir)
            p.SetBool("LastMeshOnly", self.sim_mesh_only)
            p.SetString("LastKind", self.sim_kind)
            try:
                FreeCAD.saveParameter()   # keep the run even if FreeCAD crashes later
            except Exception:
                pass
            self.last_status = 20
            self._show_sim()
            self.status_label.setText("Launched" + (f" ({', '.join(notes)})" if notes else "")
                                      + ". Status is refreshed every 2 minutes.")
            FreeCAD.Console.PrintMessage(f"cloudHPC: simulation {self.sim_id} launched in folder "
                                         f"{self.sim_folder}\n")
            self.timer.start()
            self._update_sim_buttons()

        elif name == "status":
            st = res.get("status") if isinstance(res, dict) else None
            try:
                st = int(st)
            except (TypeError, ValueError):
                pass
            self.last_status = st
            self.status_label.setText(f"Status: <b>{api.STATUS.get(st, st)}</b>")
            if st in api.ACTIVE_STATUS:
                if not self.timer.isActive():
                    self.timer.start()
            else:
                self.timer.stop()
                if st == 10:
                    self.status_label.setText("Status: <b>Completed</b> - results ready to download")
                elif st == 60:
                    self.status_label.setText("Status: <b>Error</b> - download the results to read the logs")
            self._update_sim_buttons()

        elif name == "stop":
            self.status_label.setText("Stop requested")
            QtCore.QTimer.singleShot(15000, self.refresh_status)

        elif name == "download":
            self._after_download(res)

    def _on_failed(self, name, err):
        if name not in BACKGROUND:
            self._idle()
        if name == "options":
            self._set_key_state(False, f"API key not accepted: {err}")
            return
        if name == "status":
            self.status_label.setText(f"Status not available: {err}")
            return
        prefix = "Launch failed" if name == "launch" else "Error"
        self.status_label.setText(f"{prefix}: {err}")
        QtGui.QMessageBox.critical(self, "cloudHPC", f"{prefix}:\n{err}")

    # ------------------------------------------------------ after download
    def _after_download(self, dest):
        msg = f"Results extracted in:\n{dest}"
        if self.sim_kind == "cfdof" and self.sim_mesh_only:
            pm = cases.find_polymesh(dest)
            same = self.case and self.case.kind == "cfdof" and self.case.case_dir == self.sim_case_dir
            mesh_case = self.case.mesh_dir if same else None
            if pm and mesh_case and QtGui.QMessageBox.question(
                    self, "cloudHPC", f"Copy the cloud mesh into the CfdOF mesh case?\n{mesh_case}",
                    QtGui.QMessageBox.Yes | QtGui.QMessageBox.No) == QtGui.QMessageBox.Yes:
                target = os.path.join(mesh_case, "constant", "polyMesh")
                shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(pm, target)
                msg += "\n\nMesh copied into the CfdOF mesh case: the next launch uses it."
                self.case_label.setText(self.case.describe())   # mesh now "ready"
                self.mesh_only.setChecked(False)
        elif self.sim_kind in ("cfdof", "openfoam"):
            foam = cases.paraview_file(dest)
            if foam:
                msg += f"\n\nOpen in ParaView: {foam}"
        elif self.sim_kind == "dualsphysics":
            vtk = cases.find_files(dest, "PartFluid*.vtk")
            if vtk:
                msg += f"\n\nParticles for ParaView: {os.path.dirname(vtk[0])}"
        elif self.sim_kind == "calculix":
            frd = cases.find_files(dest, "*.frd")
            if frd and self.case and self.case.analysis is not None \
                    and self.case.case_dir == self.sim_case_dir:
                try:
                    from feminout import importCcxFrdResults
                    importCcxFrdResults.importFrd(frd[0], self.case.analysis)
                    msg += "\n\nCalculiX results loaded into the analysis."
                except Exception as e:  # noqa: BLE001
                    msg += f"\n\n.frd not loaded automatically ({e}): {frd[0]}"
        self.status_label.setText(f"Results in {dest}")
        box = QtGui.QMessageBox(QtGui.QMessageBox.Information, "cloudHPC", msg, parent=self)
        open_btn = box.addButton("Open folder", QtGui.QMessageBox.ActionRole)
        box.addButton(QtGui.QMessageBox.Ok)
        (box.exec if hasattr(box, "exec") else box.exec_)()
        if box.clickedButton() == open_btn:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(dest))


def open_url(url):
    webbrowser.open(url)
