"""Interactive CPU-only Dependency Graph visualization powered by NetworkX and QGraphicsView."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import PurePosixPath

import networkx as nx
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF, QWheelEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import ProjectIndexedEvent
from lior.contracts.project import ConfidenceLevel, DependencyEdge


class _NodeRectItem(QGraphicsRectItem):
    """Clickable node rectangle representing a repository file."""

    def __init__(
        self,
        node_id: str,
        rect: QRectF,
        on_selected: Callable[[str], None],
    ) -> None:
        super().__init__(rect)
        self.node_id = node_id
        self._on_selected = on_selected
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(node_id)
        self.setZValue(2)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        super().mousePressEvent(event)
        self._on_selected(self.node_id)


class _InteractiveGraphView(QGraphicsView):
    """Zoomable, pannable QGraphicsView for dependency graph exploration."""

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(QColor("#0B0E14")))
        self.setFrameShape(QFrame.Shape.NoFrame)

    def wheelEvent(self, event: QWheelEvent) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)


class DependencyGraphPage(QWidget):
    """Displays static module dependencies with confidence styling and node inspection."""

    def __init__(
        self,
        ctx: ApplicationContext,
        on_open_file: Callable[[str, int], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._on_open_file = on_open_file
        self._selected_node: str | None = None
        self._node_items: dict[str, _NodeRectItem] = {}
        self._edge_items: list[tuple[DependencyEdge, QGraphicsPathItem]] = []
        self._all_edges: list[DependencyEdge] = []
        self._cycles: list[list[str]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        # Controls row
        ctrl = QHBoxLayout()
        ctrl.setSpacing(10)

        title = QLabel("Dependency Graph")
        title.setObjectName("PageTitle")
        ctrl.addWidget(title)
        ctrl.addStretch()

        self._filter_edit = QLineEdit()
        self._filter_edit.setPlaceholderText("Filter nodes by file/module...")
        self._filter_edit.setFixedWidth(220)
        self._filter_edit.textChanged.connect(lambda _: self._rebuild_graph())
        ctrl.addWidget(self._filter_edit)

        self._include_inferred_cb = QCheckBox("Include Inferred Calls/Inherits")
        self._include_inferred_cb.stateChanged.connect(lambda _: self._rebuild_graph())
        ctrl.addWidget(self._include_inferred_cb)

        self._cycles_only_cb = QCheckBox("Cycles Only")
        self._cycles_only_cb.stateChanged.connect(lambda _: self._rebuild_graph())
        ctrl.addWidget(self._cycles_only_cb)

        self._focus_cb = QCheckBox("Focus Selected Neighborhood")
        self._focus_cb.stateChanged.connect(lambda _: self._rebuild_graph())
        ctrl.addWidget(self._focus_cb)

        fit_btn = QPushButton("Fit View")
        fit_btn.setObjectName("SecondaryButton")
        fit_btn.clicked.connect(self._fit_view)
        ctrl.addWidget(fit_btn)
        layout.addLayout(ctrl)

        # Legend
        legend = QLabel(
            "Solid line = Confirmed static import/inherit  •  Dashed line = Potential / Inferred  •  "
            "Blue = Selected  •  Teal = Incoming dependents  •  Amber = Outgoing dependencies"
        )
        legend.setObjectName("MutedText")
        legend.setWordWrap(True)
        layout.addWidget(legend)

        # Splitter: Graph Canvas | Node Inspector
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self._scene = QGraphicsScene(self)
        self._view = _InteractiveGraphView(self._scene, self)
        canvas_frame = QFrame()
        canvas_frame.setObjectName("Card")
        cf_layout = QVBoxLayout(canvas_frame)
        cf_layout.setContentsMargins(2, 2, 2, 2)
        cf_layout.addWidget(self._view)
        splitter.addWidget(canvas_frame)

        # Inspector panel
        insp_card = QFrame()
        insp_card.setObjectName("Card")
        insp_l = QVBoxLayout(insp_card)
        insp_l.setContentsMargins(14, 14, 14, 14)
        insp_l.setSpacing(10)

        self._insp_title = QLabel("Node Inspector")
        self._insp_title.setObjectName("SectionHeading")
        self._insp_title.setWordWrap(True)
        insp_l.addWidget(self._insp_title)

        self._insp_summary = QLabel("Click a node in the graph to inspect incoming and outgoing dependencies.")
        self._insp_summary.setObjectName("MutedText")
        self._insp_summary.setWordWrap(True)
        insp_l.addWidget(self._insp_summary)

        self._open_file_btn = QPushButton("Open in Codebase Explorer")
        self._open_file_btn.setObjectName("PrimaryButton")
        self._open_file_btn.setEnabled(False)
        self._open_file_btn.clicked.connect(self._on_open_selected)
        insp_l.addWidget(self._open_file_btn)

        in_lbl = QLabel("Incoming Dependents (Who uses this)")
        in_lbl.setObjectName("SectionHeading")
        insp_l.addWidget(in_lbl)
        self._incoming_list = QListWidget()
        self._incoming_list.setStyleSheet(
            "QListWidget { background-color: #0E131D; border: 1px solid #1E283A; border-radius: 6px; }"
        )
        self._incoming_list.itemClicked.connect(self._on_edge_item_clicked)
        insp_l.addWidget(self._incoming_list, 1)

        out_lbl = QLabel("Outgoing Dependencies (What this uses)")
        out_lbl.setObjectName("SectionHeading")
        insp_l.addWidget(out_lbl)
        self._outgoing_list = QListWidget()
        self._outgoing_list.setStyleSheet(
            "QListWidget { background-color: #0E131D; border: 1px solid #1E283A; border-radius: 6px; }"
        )
        self._outgoing_list.itemClicked.connect(self._on_edge_item_clicked)
        insp_l.addWidget(self._outgoing_list, 1)

        splitter.addWidget(insp_card)
        splitter.setSizes([820, 340])
        layout.addWidget(splitter, 1)

        self._ctx.event_bus.subscribe(ProjectIndexedEvent, lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        self._selected_node = None
        self._rebuild_graph()

    def _rebuild_graph(self) -> None:
        self._scene.clear()
        self._node_items.clear()
        self._edge_items.clear()

        index = self._ctx.project_service.active_index
        if index is None:
            self._insp_title.setText("No Project Indexed")
            self._insp_summary.setText("Scan a project folder in Project Intelligence first.")
            self._open_file_btn.setEnabled(False)
            self._incoming_list.clear()
            self._outgoing_list.clear()
            return

        overview = index.get_overview()
        self._cycles = overview.cycles if overview else []
        all_files = [f.rel_path for f in index.list_files()]
        raw_edges = index.list_edges()

        if self._include_inferred_cb.isChecked():
            self._all_edges = raw_edges
        else:
            self._all_edges = [e for e in raw_edges if e.edge_kind == "imports"]

        visible_nodes = set(all_files)
        if self._cycles_only_cb.isChecked():
            cycle_nodes = {n for cyc in self._cycles for n in cyc}
            visible_nodes &= cycle_nodes

        q = self._filter_edit.text().strip().lower()
        if q:
            matched = {n for n in visible_nodes if q in n.lower()}
            neighbors = set(matched)
            for e in self._all_edges:
                if e.source in matched:
                    neighbors.add(e.target)
                if e.target in matched:
                    neighbors.add(e.source)
            visible_nodes &= neighbors

        if self._focus_cb.isChecked() and self._selected_node and self._selected_node in visible_nodes:
            hood = {self._selected_node}
            for e in self._all_edges:
                if e.source == self._selected_node:
                    hood.add(e.target)
                if e.target == self._selected_node:
                    hood.add(e.source)
            visible_nodes &= hood

        visible_edges = [
            e for e in self._all_edges if e.source in visible_nodes and e.target in visible_nodes
        ]

        # Only show nodes with edges if there are many unlinked config/doc files, unless filtered
        if not q and not self._cycles_only_cb.isChecked() and visible_edges:
            connected = {e.source for e in visible_edges} | {e.target for e in visible_edges}
            if len(connected) > 0 and len(visible_nodes) > 40:
                visible_nodes = connected

        # Cap render count cleanly for responsiveness
        sorted_nodes = sorted(visible_nodes)[:120]
        kept_set = set(sorted_nodes)
        visible_edges = [e for e in visible_edges if e.source in kept_set and e.target in kept_set]

        if not sorted_nodes:
            msg = self._scene.addSimpleText("No matching nodes to display.")
            msg.setBrush(QBrush(QColor("#8D9BB0")))
            return

        # Compute deterministic NetworkX layout
        g = nx.DiGraph()
        g.add_nodes_from(sorted_nodes)
        for e in visible_edges:
            g.add_edge(e.source, e.target)

        if len(sorted_nodes) == 1:
            pos = {sorted_nodes[0]: (0.0, 0.0)}
        else:
            scale = max(320.0, len(sorted_nodes) * 42.0)
            raw_pos = nx.spring_layout(g, k=1.6 / math.sqrt(len(sorted_nodes)), iterations=60, seed=42)
            pos = {n: (float(xy[0]) * scale, float(xy[1]) * scale) for n, xy in raw_pos.items()}

        node_w, node_h = 164.0, 42.0
        centers: dict[str, QPointF] = {}
        font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)

        for nid in sorted_nodes:
            cx, cy = pos[nid]
            centers[nid] = QPointF(cx, cy)
            rect = QRectF(cx - node_w / 2, cy - node_h / 2, node_w, node_h)
            item = _NodeRectItem(nid, rect, self._on_node_clicked)
            self._scene.addItem(item)
            self._node_items[nid] = item

            short = PurePosixPath(nid).name
            if len(short) > 21:
                short = short[:19] + "…"
            txt = QGraphicsSimpleTextItem(short, item)
            txt.setFont(font)
            txt.setBrush(QBrush(QColor("#E6EDF7")))
            tb = txt.boundingRect()
            txt.setPos(cx - tb.width() / 2, cy - tb.height() / 2)

        for e in visible_edges:
            p1 = centers[e.source]
            p2 = centers[e.target]
            path = self._build_edge_path(p1, p2, node_w, node_h)
            e_item = QGraphicsPathItem(path)
            e_item.setZValue(1)
            e_item.setToolTip(
                f"{e.source} -> {e.target}\n{e.edge_kind} ({e.confidence.value})\nLines: {e.line_numbers}"
            )
            self._scene.addItem(e_item)
            self._edge_items.append((e, e_item))

        self._apply_selection_styles()
        self._fit_view()

    @staticmethod
    def _build_edge_path(p1: QPointF, p2: QPointF, nw: float, nh: float) -> QPainterPath:
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        dist = math.hypot(dx, dy) or 1.0
        ux, uy = dx / dist, dy / dist

        # Trim endpoint near rectangle boundary
        margin = max(abs(ux) * (nw / 2 + 4), abs(uy) * (nh / 2 + 4))
        margin = min(margin, dist * 0.42)
        start = QPointF(p1.x() + ux * margin, p1.y() + uy * margin)
        end = QPointF(p2.x() - ux * margin, p2.y() - uy * margin)

        path = QPainterPath(start)
        path.lineTo(end)

        # Arrowhead
        arrow_len = 9.0
        angle = math.atan2(dy, dx)
        a1 = QPointF(
            end.x() - arrow_len * math.cos(angle - math.pi / 7),
            end.y() - arrow_len * math.sin(angle - math.pi / 7),
        )
        a2 = QPointF(
            end.x() - arrow_len * math.cos(angle + math.pi / 7),
            end.y() - arrow_len * math.sin(angle + math.pi / 7),
        )
        poly = QPolygonF([end, a1, a2])
        path.addPolygon(poly)
        return path

    def _on_node_clicked(self, node_id: str) -> None:
        self._selected_node = node_id
        self._apply_selection_styles()
        self._populate_inspector(node_id)

    def _apply_selection_styles(self) -> None:
        sel = self._selected_node
        incoming_nodes: set[str] = set()
        outgoing_nodes: set[str] = set()
        if sel:
            for e, _ in self._edge_items:
                if e.target == sel:
                    incoming_nodes.add(e.source)
                if e.source == sel:
                    outgoing_nodes.add(e.target)

        for nid, item in self._node_items.items():
            if sel is None:
                item.setBrush(QBrush(QColor("#161E2E")))
                item.setPen(QPen(QColor("#2D3D5A"), 1.4))
                item.setOpacity(1.0)
            elif nid == sel:
                item.setBrush(QBrush(QColor("#1D3A6E")))
                item.setPen(QPen(QColor("#60A5FA"), 2.4))
                item.setOpacity(1.0)
            elif nid in incoming_nodes:
                item.setBrush(QBrush(QColor("#112D27")))
                item.setPen(QPen(QColor("#34D399"), 2.0))
                item.setOpacity(1.0)
            elif nid in outgoing_nodes:
                item.setBrush(QBrush(QColor("#2B2110")))
                item.setPen(QPen(QColor("#F59E0B"), 2.0))
                item.setOpacity(1.0)
            else:
                item.setBrush(QBrush(QColor("#111622")))
                item.setPen(QPen(QColor("#1E283A"), 1.0))
                item.setOpacity(0.38)

        for e, e_item in self._edge_items:
            is_confirmed = e.confidence == ConfidenceLevel.CONFIRMED_STATIC
            pen_style = Qt.PenStyle.SolidLine if is_confirmed else Qt.PenStyle.DashLine
            if sel is None:
                color = QColor("#4A628A") if is_confirmed else QColor("#64748B")
                pen = QPen(color, 1.4, pen_style)
                e_item.setOpacity(0.85)
            elif e.source == sel:
                pen = QPen(QColor("#F59E0B"), 2.2, pen_style)
                e_item.setOpacity(1.0)
            elif e.target == sel:
                pen = QPen(QColor("#34D399"), 2.2, pen_style)
                e_item.setOpacity(1.0)
            else:
                pen = QPen(QColor("#253044"), 1.0, pen_style)
                e_item.setOpacity(0.2)
            e_item.setPen(pen)

    def _populate_inspector(self, node_id: str) -> None:
        self._insp_title.setText(node_id)
        self._open_file_btn.setEnabled(True)

        incoming = [e for e in self._all_edges if e.target == node_id]
        outgoing = [e for e in self._all_edges if e.source == node_id]
        in_cycle = any(node_id in cyc for cyc in self._cycles)
        cycle_note = " • Involved in import cycle!" if in_cycle else ""
        self._insp_summary.setText(
            f"Incoming: {len(incoming)}  •  Outgoing: {len(outgoing)}{cycle_note}"
        )

        self._incoming_list.clear()
        for e in incoming:
            lines = ", ".join(map(str, e.line_numbers[:4]))
            item = QListWidgetItem(
                f"{e.source}\n[{e.edge_kind} | {e.confidence.value}] L{lines}"
            )
            item.setData(Qt.ItemDataRole.UserRole, (e.source, e.line_numbers[0] if e.line_numbers else 1))
            self._incoming_list.addItem(item)
        if not incoming:
            self._incoming_list.addItem("No incoming static dependencies.")

        self._outgoing_list.clear()
        for e in outgoing:
            lines = ", ".join(map(str, e.line_numbers[:4]))
            item = QListWidgetItem(
                f"{e.target}\n[{e.edge_kind} | {e.confidence.value}] L{lines}"
            )
            item.setData(Qt.ItemDataRole.UserRole, (e.target, 1))
            self._outgoing_list.addItem(item)
        if not outgoing:
            self._outgoing_list.addItem("No outgoing internal dependencies.")

    def _on_open_selected(self) -> None:
        if self._selected_node:
            self._on_open_file(self._selected_node, 1)

    def _on_edge_item_clicked(self, item: QListWidgetItem) -> None:
        payload = item.data(Qt.ItemDataRole.UserRole)
        if payload:
            rel, _line = payload
            if rel in self._node_items:
                self._on_node_clicked(str(rel))

    def _fit_view(self) -> None:
        rect = self._scene.itemsBoundingRect()
        if not rect.isEmpty():
            self._view.fitInView(rect.adjusted(-40, -40, 40, 40), Qt.AspectRatioMode.KeepAspectRatio)
