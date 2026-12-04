// The password picker (passwords.py serve): a search field over the ranked entries, on one card
// in the middle of the screen. Enter types the password into the field the picker was opened
// over, Shift+Enter the username; Ctrl+C only copies the password, Ctrl+O opens the site; Escape or
// clicking elsewhere hides it. The window lives for the whole session and is
// only hidden, so the next Ctrl+Alt+P shows it without loading anything.
import QtQuick
import QtQuick.Window
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami
import Spawnkit

Window {
    id: root
    width: 640
    height: card.height + Theme.shadowPad * 2
    visible: false
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    title: "Passwords"

    property int current: 0
    readonly property var results: picker.results
    readonly property var selected: results.length > 0 ? results[Math.min(current, results.length - 1)] : null

    function pick(field, inject) {
        if (!selected || (field === "username" && !selected.username)) return
        picker.pick(selected.id, field, inject)
        root.hide()
    }

    Connections {
        target: picker
        function onShown() {
            field.text = ""
            root.current = 0
            root.show()
            root.raise()
            root.requestActivate()
            field.forceActiveFocus()
        }
        function onResultsChanged() { root.current = 0; list.positionViewAtBeginning() }
    }
    onActiveChanged: if (!active && visible) hide()

    Rectangle {
        id: card
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.shadowPad }
        height: column.implicitHeight + Theme.s3 * 2
        radius: Theme.radiusCard
        color: Theme.surface
        border.color: Theme.edge
        border.width: 1

        ColumnLayout {
            id: column
            anchors { fill: parent; margins: Theme.s3 }
            spacing: Theme.s2

            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: Theme.s2
                spacing: Theme.s3
                Kirigami.Icon {
                    source: "search"
                    implicitWidth: 20; implicitHeight: 20
                    isMask: true
                    color: Theme.textTertiary
                }
                QQC2.TextField {
                    id: field
                    Layout.fillWidth: true
                    placeholderText: "Site, account or service"
                    font.family: Theme.font
                    font.pointSize: Theme.leadSize * 1.15
                    background: null
                    color: Theme.text
                    onTextEdited: picker.search(text)
                    Keys.onPressed: event => {
                        const ctrl = event.modifiers & Qt.ControlModifier
                        if (event.key === Qt.Key_Down || (ctrl && event.key === Qt.Key_N)) {
                            root.current = Math.min(root.current + 1, root.results.length - 1)
                        } else if (event.key === Qt.Key_Up || (ctrl && event.key === Qt.Key_P)) {
                            root.current = Math.max(root.current - 1, 0)
                        } else if (event.key === Qt.Key_PageDown) {
                            root.current = Math.min(root.current + 8, root.results.length - 1)
                        } else if (event.key === Qt.Key_PageUp) {
                            root.current = Math.max(root.current - 8, 0)
                        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                            root.pick(event.modifiers & Qt.ShiftModifier ? "username" : "password", true)
                        } else if (ctrl && event.key === Qt.Key_C) {
                            root.pick(event.modifiers & Qt.ShiftModifier ? "username" : "password", false)
                        } else if (ctrl && event.key === Qt.Key_O) {
                            if (root.selected && root.selected.url) { picker.openSite(root.selected.id); root.hide() }
                        } else if (ctrl && event.key >= Qt.Key_1 && event.key <= Qt.Key_9) {
                            const i = event.key - Qt.Key_1
                            if (i < root.results.length) { root.current = i; root.pick("password", true) }
                        } else if (event.key === Qt.Key_Escape) {
                            root.hide()
                        } else {
                            return
                        }
                        list.positionViewAtIndex(root.current, ListView.Contain)
                        event.accepted = true
                    }
                }
            }

            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.hairline }

            Text {
                Layout.fillWidth: true
                Layout.margins: Theme.s3
                visible: picker.status.length > 0 || root.results.length === 0
                text: picker.status.length > 0 ? picker.status : "No match"
                color: Theme.textTertiary
                font.family: Theme.font
                font.pointSize: Theme.base
            }

            ListView {
                id: list
                Layout.fillWidth: true
                implicitHeight: Math.min(contentHeight, 8 * 52)
                visible: root.results.length > 0
                clip: true
                model: root.results
                currentIndex: root.current
                boundsBehavior: Flickable.StopAtBounds
                highlightMoveDuration: 0

                delegate: Rectangle {
                    id: row
                    required property var modelData
                    required property int index
                    readonly property bool active: index === root.current
                    width: ListView.view.width
                    height: 52
                    radius: Theme.radiusMd
                    color: active ? Theme.accentTint : mouse.containsMouse ? Theme.hover : "transparent"

                    MouseArea {
                        id: mouse
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: { root.current = row.index; root.pick("password", true) }
                    }

                    RowLayout {
                        anchors { fill: parent; leftMargin: Theme.s3; rightMargin: Theme.s3 }
                        spacing: Theme.s3

                        Rectangle {
                            readonly property real hue: {
                                let h = 0
                                const s = row.modelData.title
                                for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360
                                return h / 360
                            }
                            implicitWidth: Theme.tileSize; implicitHeight: Theme.tileSize
                            radius: Theme.radiusMd
                            color: Qt.hsla(hue, 0.55, Theme.dark ? 0.62 : 0.5, Theme.dark ? 0.2 : 0.14)
                            Kirigami.Icon {
                                anchors.centerIn: parent
                                visible: row.modelData.kind === "key"
                                width: 18; height: 18
                                source: "dialog-password"
                            }
                            Text {
                                anchors.centerIn: parent
                                visible: row.modelData.kind !== "key"
                                text: row.modelData.monogram
                                font.family: Theme.display
                                font.pointSize: Theme.leadSize
                                font.weight: Font.DemiBold
                                color: Qt.hsla(parent.hue, 0.6, Theme.dark ? 0.78 : 0.38, 1)
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            Text {
                                Layout.fillWidth: true
                                text: row.modelData.title
                                elide: Text.ElideRight
                                color: Theme.text
                                font.family: Theme.font
                                font.pointSize: Theme.base
                                font.weight: Font.Medium
                            }
                            Text {
                                Layout.fillWidth: true
                                visible: text.length > 0
                                text: row.modelData.subtitle
                                elide: Text.ElideRight
                                color: Theme.textSecondary
                                font.family: Theme.font
                                font.pointSize: Theme.metaSize
                            }
                        }
                        Text {
                            visible: row.index < 9
                            text: "Ctrl+" + (row.index + 1)
                            color: row.active ? Theme.accent : Theme.textTertiary
                            font.family: Theme.mono
                            font.pointSize: Theme.microSize
                        }
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                Layout.leftMargin: Theme.s2
                text: "Enter type password   ⇧Enter type username   Ctrl+C copy   Ctrl+O open site   Esc close"
                color: Theme.textTertiary
                font.family: Theme.font
                font.pointSize: Theme.microSize
            }
        }
    }
}
