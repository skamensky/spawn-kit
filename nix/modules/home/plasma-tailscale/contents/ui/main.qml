// The panel has no system tray, so this shows the one tray icon that is wanted there: it finds
// `tailscale systray` among the registered tray items, draws its state and opens its own menu
// (com.canonical.dbusmenu). Hidden while that program is not running. Plasma's StatusNotifierModel
// would supply the item, but it crashes outside Plasma's system tray applet.
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.extras as PlasmaExtras
import org.kde.plasma.workspace.dbus as DBus
import org.kde.kirigami as Kirigami

PlasmoidItem {
    id: root

    property string service: ""
    property string path: ""
    property string connection: ""
    // The menu's top level entries, kept current so that a click opens it without waiting.
    property var entries: []

    readonly property bool offline: ["", "Disconnected", "Connecting"].includes(connection)
    readonly property bool exitNode: connection === "Using exit node"
    readonly property bool exitNodeOffline: connection === "Exit node offline"

    Plasmoid.status: service ? PlasmaCore.Types.ActiveStatus : PlasmaCore.Types.HiddenStatus
    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    // Without a full representation Plasma shows the bare root item and never the compact one.
    preferredRepresentation: fullRepresentation
    toolTipMainText: "Tailscale"
    toolTipSubText: connection

    // Basic values arrive wrapped ({ value: ... }), booleans and containers bare.
    function plain(wrapped) {
        return wrapped !== null && typeof wrapped === "object" && "value" in wrapped ? wrapped.value : wrapped;
    }

    function call(message, done) {
        const reply = DBus.SessionBus.asyncCall(message);
        const finish = () => { if (!reply.isError) done(reply.values); };
        if (reply.isFinished)
            finish();
        else
            reply.finished.connect(finish);
    }

    function readProperty(service, path, iface, name, done) {
        call({
            service: service, path: path, iface: "org.freedesktop.DBus.Properties", member: "Get",
            arguments: [iface, name], signature: "(ss)"
        }, values => done(plain(values[0])));
    }

    function findItem() {
        readProperty("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
            "RegisteredStatusNotifierItems", items => items.forEach(item => adopt(String(plain(item)))));
    }

    function adopt(item) {
        const slash = item.indexOf("/");
        const service = item.slice(0, slash), path = item.slice(slash);
        readProperty(service, path, "org.kde.StatusNotifierItem", "Id", id => {
            if (id !== "tailscale")
                return;
            root.service = service;
            root.path = path;
            refresh();
        });
    }

    function refresh() {
        const from = service;
        if (!from)
            return;
        readProperty(from, path, "org.kde.StatusNotifierItem", "Title", title => {
            if (from === root.service)
                connection = title;
        });
        call({
            service: from, path: path + "/menu", iface: "com.canonical.dbusmenu", member: "GetLayout",
            arguments: [0, -1, []], signature: "(iias)"
        }, values => {
            if (from === root.service)
                entries = values[1][2].map(parse);
        });
    }

    function parse(node) {
        const [id, properties, children] = node;
        const get = (name, fallback) => name in properties ? plain(properties[name]) : fallback;
        return {
            id: plain(id),
            text: get("label", "").replace(/&/g, "&&"),
            separator: get("type", "") === "separator",
            visible: get("visible", true),
            enabled: get("enabled", true),
            checkable: get("toggle-type", "") !== "",
            checked: get("toggle-state", 0) === 1,
            children: children.map(parse)
        };
    }

    function activate(id) {
        call({
            service: service, path: path + "/menu", iface: "com.canonical.dbusmenu", member: "Event",
            arguments: [id, "clicked", new DBus.variant(0), 0], signature: "(isvu)"
        }, () => {});
    }

    Component.onCompleted: findItem()

    DBus.SignalWatcher {
        busType: DBus.BusType.Session
        service: "org.kde.StatusNotifierWatcher"
        path: "/StatusNotifierWatcher"
        iface: "org.kde.StatusNotifierWatcher"
        function dbusStatusNotifierItemRegistered(item) { root.adopt(String(root.plain(item))); }
        function dbusStatusNotifierItemUnregistered(item) {
            if (String(root.plain(item)) !== root.service + root.path)
                return;
            root.service = "";
            root.connection = "";
            root.entries = [];
        }
    }

    // The program rebuilds its menu in many small steps; read it once they settle.
    Timer {
        id: settle
        interval: 100
        onTriggered: root.refresh()
    }
    DBus.SignalWatcher {
        enabled: root.service !== ""
        busType: DBus.BusType.Session
        service: root.service
        path: root.path
        iface: "org.kde.StatusNotifierItem"
        function dbusNewTitle() { settle.restart(); }
        function dbusNewIcon() { settle.restart(); }
    }
    DBus.SignalWatcher {
        enabled: root.service !== ""
        busType: DBus.BusType.Session
        service: root.service
        path: root.path + "/menu"
        iface: "com.canonical.dbusmenu"
        function dbusLayoutUpdated(revision, parent) { settle.restart(); }
        function dbusItemsPropertiesUpdated(updated, removed) { settle.restart(); }
    }

    Component {
        id: menuComponent
        PlasmaExtras.Menu {
            placement: PlasmaExtras.Menu.TopPosedLeftAlignedPopup
        }
    }
    Component {
        id: itemComponent
        PlasmaExtras.MenuItem {}
    }

    function build(entries, visualParent) {
        const menu = menuComponent.createObject(root, { visualParent: visualParent });
        for (const entry of entries) {
            const item = itemComponent.createObject(menu, {
                text: entry.text, separator: entry.separator, visible: entry.visible,
                enabled: entry.enabled, checkable: entry.checkable, checked: entry.checked
            });
            item.clicked.connect(() => root.activate(entry.id));
            menu.addMenuItem(item);
            if (entry.children.length)
                build(entry.children, item.action);
        }
        return menu;
    }

    fullRepresentation: MouseArea {
        id: button
        Layout.minimumWidth: Kirigami.Units.iconSizes.smallMedium + Kirigami.Units.smallSpacing * 2
        Layout.preferredWidth: Layout.minimumWidth
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        property var menu: null

        onPressed: {
            if (menu)
                menu.destroy();
            menu = root.build(root.entries, button);
            menu.openRelative();
        }

        // Tailscale's mark, nine dots with a bright T; all are dim while disconnected.
        Grid {
            id: mark
            anchors.centerIn: parent
            readonly property real dot: Math.round(Kirigami.Units.iconSizes.smallMedium * 0.2)
            columns: 3
            spacing: Math.round(dot * 0.6)
            Repeater {
                model: 9
                Rectangle {
                    required property int index
                    width: mark.dot
                    height: mark.dot
                    radius: width / 2
                    color: Kirigami.Theme.textColor
                    opacity: !root.offline && [3, 4, 5, 7].includes(index) ? 1 : 0.35
                }
            }
        }
        // Traffic leaves through an exit node: a green badge, red when that node is offline.
        Rectangle {
            visible: root.exitNode || root.exitNodeOffline
            anchors { right: mark.right; bottom: mark.bottom; margins: -mark.dot / 2 }
            width: mark.dot * 1.6
            height: width
            radius: width / 2
            color: root.exitNodeOffline ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.positiveTextColor
        }
    }
}
