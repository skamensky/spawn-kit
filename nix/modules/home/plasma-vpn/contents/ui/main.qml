// The VPNs in use: a mark for Tailscale and one for ExpressVPN, side by side when both are on,
// and a dim shield when neither is. A click opens that VPN's menu, with the other's inside it.
//
// Tailscale: the panel has no system tray, so this finds `tailscale systray` among the registered
// tray items and shows its state and its own menu (com.canonical.dbusmenu). Plasma's
// StatusNotifierModel would supply the item, but it crashes outside Plasma's system tray applet.
// ExpressVPN: its tray icon exists only while its window runs, so spawnkit-vpn supplies the state
// and the menu is built here.
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.extras as PlasmaExtras
import org.kde.plasma.plasma5support as P5Support
import org.kde.plasma.workspace.dbus as DBus
import org.kde.notification
import org.kde.kirigami as Kirigami

PlasmoidItem {
    id: root

    property string service: ""
    property string path: ""
    property string connection: ""
    // Tailscale's top level menu entries, kept current so that a click opens it without waiting.
    property var entries: []

    readonly property string tool: "@vpn@"
    // spawnkit-vpn's report on ExpressVPN, null where it is not installed.
    property var express: null
    property var countries: []

    readonly property bool offline: ["", "Disconnected", "Connecting"].includes(connection)
    readonly property bool exitNode: connection === "Using exit node"
    readonly property bool exitNodeOffline: connection === "Exit node offline"

    readonly property bool expressOn: express !== null && !["Disconnected", "Unavailable"].includes(express.state)
    readonly property bool expressSettled: express !== null && express.state === "Connected"
    readonly property string expressText: {
        if (!express)
            return "";
        if (!express.signed_in)
            return express.state === "Unavailable" ? "Not running" : "Not signed in";
        // DisconnectingToReconnect and the like read as words.
        const state = express.state.replace(/([a-z])([A-Z])/g, "$1 $2");
        return expressOn && express.region_name ? state + " · " + express.region_name : state;
    }

    Plasmoid.status: service || express ? PlasmaCore.Types.ActiveStatus : PlasmaCore.Types.HiddenStatus
    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    // Without a full representation Plasma shows the bare root item and never the compact one.
    preferredRepresentation: fullRepresentation
    toolTipMainText: "VPN"
    toolTipSubText: [service ? "Tailscale: " + connection : "", express ? "ExpressVPN: " + expressText : ""]
        .filter(line => line).join("\n")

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
            children: children.map(parse),
            run: () => activate(plain(id))
        };
    }

    function activate(id) {
        call({
            service: service, path: path + "/menu", iface: "com.canonical.dbusmenu", member: "Event",
            arguments: [id, "clicked", new DBus.variant(0), 0], signature: "(isvu)"
        }, () => {});
    }

    function quoted(text) {
        return "'" + text.replace(/'/g, "'\\''") + "'";
    }

    function adoptExpress(report) {
        const signedIn = report !== null && report.signed_in;
        express = report;
        if (signedIn && !regionsRunner.connectedSources.length)
            regionsRunner.connectSource(tool + " regions");
        else if (!signedIn)
            countries = [];
    }

    // The click shows at once; the tool's answer, or the watcher, then says what really happened.
    function drive(command, state, region) {
        express = Object.assign({}, express, { state: state }, region ? { region: region.id, region_name: region.name } : {});
        driver.connectSource(tool + " " + command);
    }

    function entry(text, run, extra) {
        return Object.assign({
            text: text.replace(/&/g, "&&"), run: run, separator: false, visible: true, enabled: true,
            checkable: false, checked: false, children: []
        }, extra);
    }

    function regionEntry(region) {
        return entry(region.name, () => drive("connect " + quoted(region.id), "Connecting", region),
            { checkable: true, checked: express.region === region.id });
    }

    function expressEntries() {
        const items = [entry(expressText, () => {}, { enabled: false })];
        if (express.signed_in) {
            items.push(expressOn
                ? entry("Disconnect", () => drive("disconnect", "Disconnecting"))
                : entry("Connect to " + express.region_name, () => drive("connect", "Connecting")));
            items.push(entry("Location", () => {}, {
                children: [regionEntry({ id: "smart", name: "Smart location" }), entry("", () => {}, { separator: true })]
                    .concat(countries.map(country => country.regions.length === 1
                        ? regionEntry(country.regions[0])
                        : entry(country.country, () => {}, { children: country.regions.map(regionEntry) })))
            }));
        }
        items.push(entry("", () => {}, { separator: true }));
        items.push(entry(express.signed_in ? "Open ExpressVPN" : "Sign in…", () => driver.connectSource(tool + " open")));
        return items;
    }

    function menuFor(vpn) {
        const tailscale = service ? entries : [];
        const expressvpn = express ? expressEntries() : [];
        const [own, other, name] = vpn === "expressvpn"
            ? [expressvpn, tailscale, "Tailscale"] : [tailscale, expressvpn, "ExpressVPN"];
        if (!own.length || !other.length)
            return own.concat(other);
        return own.concat([entry("", () => {}, { separator: true }), entry(name, () => {}, { children: other })]);
    }

    Component.onCompleted: {
        findItem();
        watcher.connectSource(tool + " wait ''");
    }

    // One command that ends when ExpressVPN's state changes, started again with the new state.
    P5Support.DataSource {
        id: watcher
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (data["exit code"] !== 0) {
                // Not installed says so and stays so until Plasma restarts.
                if (root.express)
                    retry.restart();
                return;
            }
            root.adoptExpress(JSON.parse(data.stdout));
            if (root.express)
                connectSource(root.tool + " wait " + root.quoted(root.express.key));
        }
    }
    Timer {
        id: retry
        interval: 5000
        onTriggered: watcher.connectSource(root.tool + " wait ''")
    }
    P5Support.DataSource {
        id: regionsRunner
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (data["exit code"] === 0)
                root.countries = JSON.parse(data.stdout);
        }
    }
    // connect, disconnect and open. After a failure, status puts back what the click assumed.
    P5Support.DataSource {
        id: driver
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (data["exit code"] !== 0) {
                failure.text = data.stderr.trim().replace(/^spawnkit-vpn: /, "");
                failure.sendEvent();
                connectSource(root.tool + " status");
            } else if (data.stdout.trim()) {
                const report = JSON.parse(data.stdout);
                root.adoptExpress("expressvpn" in report ? report.expressvpn : report);
            }
        }
    }
    Notification {
        id: failure
        componentName: "plasma_workspace"
        eventId: "warning"
        title: "ExpressVPN"
        iconName: "expressvpn"
    }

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
            item.clicked.connect(entry.run);
            menu.addMenuItem(item);
            if (entry.children.length)
                build(entry.children, item.action);
        }
        return menu;
    }

    component Mark: MouseArea {
        id: button
        required property string vpn
        Layout.fillHeight: true
        Layout.preferredWidth: Kirigami.Units.iconSizes.smallMedium + Kirigami.Units.smallSpacing * 2
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        property var menu: null

        onPressed: {
            if (menu)
                menu.destroy();
            menu = root.build(root.menuFor(vpn), button);
            menu.openRelative();
        }
    }

    fullRepresentation: RowLayout {
        spacing: 0
        Layout.minimumWidth: implicitWidth
        Layout.preferredWidth: implicitWidth

        Mark {
            vpn: "tailscale"
            visible: root.service !== "" && !root.offline
            // Tailscale's mark, nine dots with a bright T.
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
                        opacity: [3, 4, 5, 7].includes(index) ? 1 : 0.35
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
        // ExpressVPN's own red mark, dim while it connects or disconnects.
        Mark {
            vpn: "expressvpn"
            visible: root.expressOn
            Kirigami.Icon {
                anchors.centerIn: parent
                width: Kirigami.Units.iconSizes.small
                height: width
                source: "/usr/share/pixmaps/expressvpn.png"
                opacity: root.expressSettled ? 1 : 0.4
            }
        }
        Mark {
            vpn: "tailscale"
            visible: (root.service === "" || root.offline) && !root.expressOn
            Kirigami.Icon {
                anchors.centerIn: parent
                width: Kirigami.Units.iconSizes.smallMedium
                height: width
                source: "security-medium-symbolic"
                fallback: "network-vpn-symbolic"
                isMask: true
                color: Kirigami.Theme.textColor
                opacity: 0.4
            }
        }
    }
}
