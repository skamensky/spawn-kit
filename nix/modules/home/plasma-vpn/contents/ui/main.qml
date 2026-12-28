// One shield for the machine's VPNs: dim when none is on, hollow for Tailscale alone, filled
// when ExpressVPN carries the traffic. A click opens a popup with a switch for each and a
// searchable list of ExpressVPN's locations.
//
// Tailscale: the panel has no system tray, so this finds `tailscale systray` among the registered
// tray items and shows its state and offers its own menu (com.canonical.dbusmenu). Plasma's
// StatusNotifierModel would supply the item, but it crashes outside Plasma's system tray applet.
// ExpressVPN: its tray icon exists only while its window runs, so spawnkit-vpn supplies the state
// and drives it.
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents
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
    // Tailscale's top level menu entries, kept current so that its button opens it without waiting.
    property var entries: []

    readonly property string tool: "@vpn@"
    // spawnkit-vpn's report on ExpressVPN, null where it is not installed.
    property var express: null
    // ExpressVPN's locations by name: [{ id, name, search }].
    property var regions: []

    readonly property bool offline: ["", "Disconnected", "Connecting"].includes(connection)
    readonly property bool tailscaleOn: service !== "" && !offline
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
    switchWidth: Kirigami.Units.gridUnit * 12
    switchHeight: Kirigami.Units.gridUnit * 12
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

    // Plasma answers a command it has just run with the old result, at once and from within
    // connectSource, so each run gets a name of its own from a shell comment.
    property int runs: 0
    function execute(source, command) {
        source.connectSource(tool + " " + command + " #" + ++runs);
    }

    // Ends the round in progress and asks afresh.
    function watch() {
        watcher.connectedSources.slice().forEach(source => watcher.disconnectSource(source));
        execute(watcher, "wait ''");
    }

    function quoted(text) {
        return "'" + text.replace(/'/g, "'\\''") + "'";
    }

    function adoptExpress(report) {
        const signedIn = report !== null && report.signed_in;
        express = report;
        if (signedIn && !regionsRunner.connectedSources.length)
            execute(regionsRunner, "regions");
        else if (!signedIn)
            regions = [];
    }

    // The click shows at once; the tool's answer, or the watcher, then says what really happened.
    function drive(command, state, region) {
        express = Object.assign({}, express, { state: state }, region ? { region: region.id, region_name: region.name } : {});
        execute(driver, command);
    }

    function connectTo(region) {
        drive("connect " + quoted(region.id), "Connecting", region);
    }

    function switchExpress(on) {
        if (on)
            drive("connect", "Connecting");
        else
            drive("disconnect", "Disconnecting");
    }

    // Tailscale's menu has the one of these two that applies.
    function switchTailscale(on) {
        const item = entries.find(entry => entry.enabled && entry.text === (on ? "Connect" : "Disconnect"));
        if (!item)
            return;
        connection = on ? "Connecting" : "Disconnected";
        item.run();
        confirm.restart();
    }

    // Every word typed has to appear, and names with words that start that way come first ("us" is
    // the USA before Australia). With nothing typed, Smart location and the one in use lead.
    function matching(query) {
        const words = query.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").split(/\s+/).filter(word => word);
        const smart = { id: "smart", name: "Smart location", search: "smart location" };
        const all = [smart].concat(regions);
        if (words.length) {
            const starts = region => words.every(word => (" " + region.search).includes(" " + word));
            const found = all.filter(region => words.every(word => region.search.includes(word)));
            return found.filter(starts).concat(found.filter(region => !starts(region)));
        }
        const used = regions.filter(region => express && region.id === express.region);
        return [smart].concat(used, regions.filter(region => !used.includes(region)));
    }

    Component.onCompleted: {
        findItem();
        watch();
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
                root.execute(watcher, "wait " + root.quoted(root.express.key));
        }
    }
    Timer {
        id: retry
        interval: 5000
        onTriggered: root.watch()
    }
    P5Support.DataSource {
        id: regionsRunner
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (data["exit code"] === 0)
                root.regions = JSON.parse(data.stdout);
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
                root.execute(driver, "status");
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
    // Puts the real state back should Tailscale ignore the switch.
    Timer {
        id: confirm
        interval: 4000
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

    compactRepresentation: MouseArea {
        id: button
        property bool wasExpanded: false
        Layout.minimumWidth: Kirigami.Units.iconSizes.smallMedium + Kirigami.Units.smallSpacing * 2
        Layout.preferredWidth: Layout.minimumWidth
        // The press takes focus from an open popup, which closes it before the click arrives.
        onPressed: wasExpanded = root.expanded
        onClicked: root.expanded = !wasExpanded

        Kirigami.Icon {
            id: shield
            anchors.centerIn: parent
            width: Kirigami.Units.iconSizes.smallMedium
            height: width
            source: root.expressOn ? "security-high-symbolic" : "security-medium-symbolic"
            fallback: "network-vpn-symbolic"
            isMask: true
            color: Kirigami.Theme.textColor
            opacity: root.expressOn && !root.expressSettled ? 0.6 : root.expressOn || root.tailscaleOn ? 1 : 0.4
        }
        // Tailscale sends traffic through an exit node: a green badge, red when that node is offline.
        Rectangle {
            visible: root.exitNode || root.exitNodeOffline
            anchors { right: shield.right; bottom: shield.bottom }
            width: Math.round(shield.width * 0.32)
            height: width
            radius: width / 2
            color: root.exitNodeOffline ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.positiveTextColor
        }
    }

    // A VPN's name, its state and its switch.
    component Header: RowLayout {
        id: header
        required property string name
        required property string detail
        required property bool on
        property bool switchable: true
        signal switched(bool on)
        default property alias extra: extras.data
        spacing: Kirigami.Units.smallSpacing

        ColumnLayout {
            spacing: 0
            PlasmaExtras.Heading {
                level: 4
                text: header.name
            }
            PlasmaComponents.Label {
                Layout.fillWidth: true
                text: header.detail
                textFormat: Text.PlainText
                elide: Text.ElideRight
                opacity: 0.7
            }
        }
        RowLayout {
            id: extras
            spacing: 0
        }
        PlasmaComponents.Switch {
            visible: header.switchable
            checked: header.on
            Accessible.name: header.name
            onToggled: {
                header.switched(checked);
                // Toggling replaced the binding with a plain value.
                checked = Qt.binding(() => header.on);
            }
        }
    }

    fullRepresentation: ColumnLayout {
        id: popup
        readonly property bool signedIn: root.express !== null && root.express.signed_in
        Layout.minimumWidth: Kirigami.Units.gridUnit * 18
        Layout.preferredWidth: Layout.minimumWidth
        Layout.maximumWidth: Layout.minimumWidth
        Layout.minimumHeight: signedIn ? Kirigami.Units.gridUnit * 24 : implicitHeight
        Layout.preferredHeight: Layout.minimumHeight
        Layout.maximumHeight: Layout.minimumHeight
        spacing: Kirigami.Units.smallSpacing

        function reset() {
            search.text = "";
            list.positionViewAtBeginning();
            search.forceActiveFocus();
        }
        Component.onCompleted: reset()
        Connections {
            target: root
            function onExpandedChanged() {
                if (!root.expanded)
                    return;
                popup.reset();
                if (root.express)
                    root.watch();
            }
        }

        Header {
            visible: root.service !== ""
            Layout.fillWidth: true
            name: "Tailscale"
            detail: root.connection
            on: root.tailscaleOn || root.connection === "Connecting"
            onSwitched: on => root.switchTailscale(on)

            // Accounts, this device and exit nodes: Tailscale's own menu.
            PlasmaComponents.ToolButton {
                id: more
                property var menu: null
                icon.name: "overflow-menu"
                display: PlasmaComponents.ToolButton.IconOnly
                text: "Tailscale menu"
                onClicked: {
                    if (menu)
                        menu.destroy();
                    menu = root.build(root.entries, more);
                    menu.openRelative();
                }
            }
        }
        Kirigami.Separator {
            visible: root.service !== "" && root.express !== null
            Layout.fillWidth: true
        }
        Header {
            visible: root.express !== null
            Layout.fillWidth: true
            name: "ExpressVPN"
            detail: root.expressText
            on: root.expressOn && root.express.state !== "Disconnecting"
            switchable: popup.signedIn
            onSwitched: on => root.switchExpress(on)

            PlasmaComponents.ToolButton {
                icon.name: "window-new"
                display: popup.signedIn ? PlasmaComponents.ToolButton.IconOnly : PlasmaComponents.ToolButton.TextBesideIcon
                text: popup.signedIn ? "Open ExpressVPN" : "Sign in…"
                onClicked: {
                    root.execute(driver, "open");
                    root.expanded = false;
                }
            }
        }
        PlasmaExtras.SearchField {
            id: search
            visible: popup.signedIn
            Layout.fillWidth: true
            placeholderText: "Search locations…"
            onTextChanged: list.currentIndex = 0
            Keys.onDownPressed: list.incrementCurrentIndex()
            Keys.onUpPressed: list.decrementCurrentIndex()
            onAccepted: list.choose(list.currentIndex)
        }
        PlasmaComponents.ScrollView {
            visible: popup.signedIn
            Layout.fillWidth: true
            Layout.fillHeight: true

            ListView {
                id: list
                clip: true
                model: popup.signedIn ? root.matching(search.text) : []
                // A new model, which each change of state brings too, would leave nothing selected.
                onModelChanged: currentIndex = 0
                highlightMoveDuration: 0

                function choose(index) {
                    if (index >= 0 && index < count)
                        root.connectTo(model[index]);
                }

                delegate: PlasmaComponents.ItemDelegate {
                    required property var modelData
                    required property int index
                    readonly property bool used: root.express !== null && root.express.region === modelData.id
                    width: ListView.view.width
                    text: modelData.name
                    highlighted: ListView.isCurrentItem
                    icon.name: used ? "checkmark" : "mark-location-symbolic"
                    onClicked: list.choose(index)
                }

                PlasmaExtras.PlaceholderMessage {
                    anchors.centerIn: parent
                    width: parent.width
                    visible: list.count === 0
                    text: "No location matches"
                }
            }
        }
        Item {
            visible: !popup.signedIn
            Layout.fillHeight: true
        }
    }
}
