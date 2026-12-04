// The password picker (passwords.py serve): a search field over the ranked entries on one card,
// and beside it a second card with every field of the highlighted entry, following the highlight.
// Enter types the password into the field the picker was opened over, Shift+Enter the username;
// Ctrl+C only copies the password, Ctrl+O opens the site. Tab moves into the fields: there
// Up/Down choose one, Enter types it, Ctrl+C copies it and Tab or Escape returns to the list.
// Ctrl+R shows the masked fields. Escape or clicking elsewhere hides the picker. The window lives
// for the whole session and is only hidden, so the next Ctrl+Alt+P shows it without loading
// anything.
import QtQuick
import QtQuick.Window
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami
import Spawnkit

Window {
    id: root
    readonly property int listWidth: 640
    readonly property int detailWidth: 440
    // Fixed at the tallest the cards get (eight rows): KWin does not always follow a resize of a
    // shown window, which clipped the list. The cards shrink inside it; the rest is transparent
    // and a click there closes the picker like a click anywhere else.
    width: Theme.shadowPad * 2 + listWidth + detailWidth
    height: Theme.shadowPad * 2 + Theme.s3 * 2 + searchRow.implicitHeight + 1 + 8 * 52
            + footer.implicitHeight + column.spacing * 3
    visible: false
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    title: "Passwords"

    property int current: 0
    readonly property var results: picker.results
    readonly property var selected: results.length > 0 ? results[Math.min(current, results.length - 1)] : null
    // The highlighted entry's fields; fieldIndex is -1 until Tab moves into them.
    property var fields: []
    property int fieldIndex: -1
    property bool reveal: false
    readonly property bool inFields: fieldIndex >= 0

    onSelectedChanged: {
        fields = selected ? picker.details(selected.id) : []
        fieldIndex = -1
    }

    function pick(field, inject) {
        if (!selected || (field === "username" && !selected.username)) return
        picker.pick(selected.id, field, inject)
        root.hide()
    }
    function useField(inject) {
        if (!selected || fieldIndex < 0 || fieldIndex >= fields.length) return
        picker.pick(selected.id, fields[fieldIndex].label, inject)
        root.hide()
    }

    Connections {
        target: picker
        function onShown() {
            field.text = ""
            root.current = 0
            root.fieldIndex = -1
            root.reveal = false
            root.show()
            root.raise()
            root.requestActivate()
            field.forceActiveFocus()
        }
        function onResultsChanged() {
            root.current = 0
            list.positionViewAtBeginning()
            // The same entry may stay on top with new fields after a sync.
            root.fields = root.selected ? picker.details(root.selected.id) : []
        }
    }
    onActiveChanged: if (!active && visible) hide()

    MouseArea {
        z: -2 // under both cards
        anchors.fill: parent
        onClicked: root.hide()
    }

    Rectangle {
        id: card
        x: Theme.shadowPad
        y: Theme.shadowPad
        width: root.listWidth
        height: column.implicitHeight + Theme.s3 * 2
        radius: Theme.radiusCard
        color: Theme.surface
        border.color: Theme.edge
        border.width: 1

        MouseArea { anchors.fill: parent } // a click on the card itself keeps it open

        ColumnLayout {
            id: column
            anchors { fill: parent; margins: Theme.s3 }
            spacing: Theme.s2

            RowLayout {
                id: searchRow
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
                    onTextEdited: { root.fieldIndex = -1; picker.search(text) }
                    Keys.onPressed: event => {
                        const ctrl = event.modifiers & Qt.ControlModifier
                        if (ctrl && event.key === Qt.Key_R) {
                            root.reveal = !root.reveal
                            event.accepted = true
                            return
                        }
                        if (root.inFields) {
                            if (event.key === Qt.Key_Down || (ctrl && event.key === Qt.Key_N)) {
                                root.fieldIndex = Math.min(root.fieldIndex + 1, root.fields.length - 1)
                            } else if (event.key === Qt.Key_Up || (ctrl && event.key === Qt.Key_P)) {
                                root.fieldIndex = Math.max(root.fieldIndex - 1, 0)
                            } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                                root.useField(true)
                            } else if (ctrl && event.key === Qt.Key_C) {
                                root.useField(false)
                            } else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab
                                       || event.key === Qt.Key_Escape) {
                                root.fieldIndex = -1
                            } else {
                                return
                            }
                            if (root.inFields) fieldList.positionViewAtIndex(root.fieldIndex, ListView.Contain)
                            event.accepted = true
                            return
                        }
                        if (event.key === Qt.Key_Tab) {
                            if (root.fields.length > 0) root.fieldIndex = 0
                        } else if (event.key === Qt.Key_Down || (ctrl && event.key === Qt.Key_N)) {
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
                    color: active ? (root.inFields ? Theme.hover : Theme.accentTint)
                                  : mouse.containsMouse ? Theme.hover : "transparent"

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
                            // A site's own icon sits on a light tile, since most are drawn for a
                            // white page; the monogram stands in until it has loaded, or for good.
                            color: siteIcon.status === Image.Ready ? "#f7f7f8"
                                 : Qt.hsla(hue, 0.55, Theme.dark ? 0.62 : 0.5, Theme.dark ? 0.2 : 0.14)
                            Image {
                                id: siteIcon
                                anchors.centerIn: parent
                                width: 24; height: 24
                                source: row.modelData.icon || ""
                                sourceSize: Qt.size(64, 64)
                                asynchronous: true
                                smooth: true; mipmap: true
                                visible: status === Image.Ready
                            }
                            Kirigami.Icon {
                                anchors.centerIn: parent
                                visible: row.modelData.kind === "key" && siteIcon.status !== Image.Ready
                                width: 18; height: 18
                                source: "dialog-password"
                            }
                            Text {
                                anchors.centerIn: parent
                                visible: row.modelData.kind !== "key" && siteIcon.status !== Image.Ready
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
                id: footer
                Layout.fillWidth: true
                Layout.leftMargin: Theme.s2
                text: root.inFields
                      ? "Enter type field   Ctrl+C copy field   Tab back to list"
                      : "Enter type password   ⇧Enter username   Tab fields   Ctrl+C copy   Ctrl+O open site"
                elide: Text.ElideRight
                color: Theme.textTertiary
                font.family: Theme.font
                font.pointSize: Theme.microSize
            }
        }
    }

    // Every field of the highlighted entry, level with its row. It slides out from under the
    // list card's right edge (z below it), so the two read as one shape joined by the card's
    // border rather than two windows.
    Rectangle {
        id: details
        z: -1
        visible: root.selected !== null && root.fields.length > 0
        x: card.x + card.width - Theme.radiusCard
        // Level with the highlighted row, kept inside the window.
        y: {
            const row = list.currentItem
            const top = row ? card.y + Theme.s3 + list.y + row.y - list.contentY - Theme.s3 : Theme.shadowPad
            return Math.max(Theme.shadowPad, Math.min(top, root.height - Theme.shadowPad - height))
        }
        width: root.detailWidth + Theme.radiusCard
        height: detailColumn.implicitHeight + Theme.s3 * 2
        radius: Theme.radiusCard
        color: Theme.surface
        border.color: root.inFields ? Theme.accent : Theme.edge
        border.width: 1

        MouseArea { anchors.fill: parent }

        ColumnLayout {
            id: detailColumn
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.s3
                      leftMargin: Theme.radiusCard + Theme.s1 }
            spacing: Theme.s1

            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: Theme.s3
                Layout.rightMargin: Theme.s3
                Layout.bottomMargin: Theme.s1
                spacing: Theme.s2
                Rectangle {
                    visible: headerIcon.status === Image.Ready
                    implicitWidth: 22; implicitHeight: 22
                    radius: 5
                    color: "#f7f7f8"
                    Image {
                        id: headerIcon
                        anchors.centerIn: parent
                        width: 16; height: 16
                        source: root.selected && root.selected.icon ? root.selected.icon : ""
                        sourceSize: Qt.size(64, 64)
                        asynchronous: true
                        smooth: true; mipmap: true
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: root.selected ? root.selected.title : ""
                    elide: Text.ElideRight
                    color: Theme.text
                    font.family: Theme.font
                    font.pointSize: Theme.leadSize
                    font.weight: Font.DemiBold
                }
                Text {
                    text: "Ctrl+R " + (root.reveal ? "hide" : "show")
                    color: Theme.textTertiary
                    font.family: Theme.mono
                    font.pointSize: Theme.microSize
                }
            }

            ListView {
                id: fieldList
                Layout.fillWidth: true
                implicitHeight: Math.min(contentHeight, 8 * 52)
                clip: true
                model: root.fields
                currentIndex: root.fieldIndex
                boundsBehavior: Flickable.StopAtBounds
                highlightMoveDuration: 0

                delegate: Rectangle {
                    id: fieldRow
                    required property var modelData
                    required property int index
                    width: ListView.view.width
                    height: 40
                    radius: Theme.radiusMd
                    color: index === root.fieldIndex ? Theme.accentTint
                         : fieldMouse.containsMouse ? Theme.hover : "transparent"

                    MouseArea {
                        id: fieldMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: { root.fieldIndex = fieldRow.index; root.useField(true) }
                    }
                    RowLayout {
                        anchors { fill: parent; leftMargin: Theme.s3; rightMargin: Theme.s3 }
                        spacing: Theme.s3
                        Text {
                            Layout.preferredWidth: 120
                            text: fieldRow.modelData.label
                            elide: Text.ElideRight
                            color: Theme.textSecondary
                            font.family: Theme.font
                            font.pointSize: Theme.metaSize
                        }
                        Text {
                            Layout.fillWidth: true
                            readonly property bool masked: fieldRow.modelData.secret && !root.reveal
                            text: masked ? "••••••••••" : fieldRow.modelData.value
                            elide: Text.ElideRight
                            color: Theme.text
                            font.family: fieldRow.modelData.secret ? Theme.mono : Theme.font
                            font.pointSize: Theme.base
                        }
                    }
                }
            }
        }
    }
}
