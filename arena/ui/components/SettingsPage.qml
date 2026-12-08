import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
ScrollView {
    id: page
    objectName: "settingsPage"
    readonly property int settingsTextSize: Theme.bodySize
    readonly property int formRowHeight: 44
    readonly property int formColumnSpacing: 8
    readonly property var judgePreferences: backend.state.judgePreferences
    readonly property real formLabelWidth: {
        const font = formMetrics.font
        const labels = ["Base URL", "API Key", "模型名称", "判别模型"]
        return Math.ceil(Math.max(...labels.map(label => formMetrics.advanceWidth(label))))
    }
    readonly property real formControlInset: formLabelWidth + formColumnSpacing
    readonly property real formActionWidth: Math.ceil(formMetrics.advanceWidth("测试中…")) + 24
    contentWidth: availableWidth
    clip: true
    rightPadding: ScrollBar.vertical.width + 8
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

    FontMetrics {
        id: formMetrics
        font.family: Theme.font; font.pixelSize: page.settingsTextSize; font.weight: Theme.bodyWeight
    }

    component FormLabel: Text {
        Layout.preferredWidth: page.formLabelWidth
        color: Theme.secondary; font: formMetrics.font
    }

    component FormAction: ArenaButton {
        Layout.preferredWidth: page.formActionWidth
        leftPadding: 12; rightPadding: 12
        textSize: page.settingsTextSize
    }

    component EvaluatorToggle: Capsules {
        optionPadding: 10
        implicitWidth: 104; implicitHeight: 32
        font.pixelSize: Theme.controlSize
        options: [{label: "启用", value: "on"}, {label: "停用", value: "off"}]
    }

    component SystemOneChoice: Button {
        id: choice
        property bool selected: false
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        implicitHeight: page.formRowHeight
        leftPadding: 12; rightPadding: 12; topPadding: 0; bottomPadding: 0
        hoverEnabled: true
        font.family: Theme.font; font.pixelSize: Theme.controlSize; font.weight: Theme.emphasisWeight
        background: Rectangle {
            radius: 10
            color: choice.selected ? Theme.accentSoft : choice.hovered ? Theme.hover : Theme.background
            border.width: 1
            border.color: choice.selected || choice.activeFocus ? Theme.accent : Theme.line
        }
        contentItem: Item {
            CenteredCaption {
                anchors.centerIn: parent
                width: Math.max(0, parent.width - 2 * (selectionIcon.width + 8))
                height: implicitHeight
                text: choice.text; font: choice.font
                color: choice.selected ? Theme.accent : Theme.text
            }
            Icon {
                id: selectionIcon
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                visible: choice.selected
                name: "check"; color: Theme.accent
                width: 16; height: 16
            }
        }
        Accessible.description: selected ? "已选中" : "未选中"
    }

    FolderDialog {
        id: directoryPicker
        objectName: "dataDirectoryPicker"
        title: "选择数据文件夹"
        currentFolder: backend.state.dataDirUrl
        acceptLabel: "使用此文件夹"; rejectLabel: "取消"
        onAccepted: backend.setDataDirectory(selectedFolder.toString())
    }
    Popup {
        id: apiClearConfirmation
        objectName: "apiClearConfirmationPopup"
        property var targetCard: null
        parent: Overlay.overlay
        width: 416; height: clearDialogContent.implicitHeight + topPadding + bottomPadding
        x: (parent.width - width) / 2; y: (parent.height - height) / 2
        modal: true; focus: true; padding: 18
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background: Rectangle { color: Theme.card; radius: 16 }
        Overlay.modal: Rectangle { color: Theme.overlay }
        contentItem: ColumnLayout {
            id: clearDialogContent
            objectName: "apiClearConfirmationGroup"
            spacing: 16
            Text {
                objectName: "apiClearConfirmationText"
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                text: apiClearConfirmation.targetCard ? "清空 " + apiClearConfirmation.targetCard.roleTitle + " 的 API 设置？" : ""
                color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.cardTitleSize; font.weight: Theme.emphasisWeight
            }
            Text {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                text: apiClearConfirmation.targetCard && apiClearConfirmation.targetCard.isSystemOne
                      ? "将清空本栏的地址、判别模型和保存过的 API Key。"
                      : "将清空本栏的地址、模型和保存过的 API Key。"
                color: Theme.secondary; font: formMetrics.font
            }
            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 8
                ArenaButton { objectName: "cancelApiClearButton"; text: "取消"; compact: true; textSize: page.settingsTextSize; kind: "ghost"; onClicked: apiClearConfirmation.close() }
                ArenaButton {
                    objectName: "confirmApiClearButton"
                    text: "确认清空"; compact: true; textSize: page.settingsTextSize; kind: "danger"
                    enabled: !!apiClearConfirmation.targetCard
                    onClicked: {
                        const card = apiClearConfirmation.targetCard
                        if (card && backend.clearApiConfig(card.modelData)) {
                            card.resetDraft()
                            apiClearConfirmation.close()
                        }
                    }
                }
            }
        }
        onClosed: targetCard = null
    }
    ColumnLayout {
        width: page.availableWidth; spacing: 20
        Repeater {
            model: ["A", "B", "C", "Judge", "SystemOne"]
            Rectangle {
                id: providerCard
                required property string modelData
                objectName: isSystemOne ? "systemOneCard" : "credentialCard" + modelData
                readonly property bool isJudge: modelData === "Judge"
                readonly property bool isSystemOne: modelData === "SystemOne"
                readonly property string roleTitle: isSystemOne ? "SystemOne 评审 · AMD Token Factory"
                    : isJudge ? "LLM Judge" : "Translator " + modelData
                readonly property var api: isSystemOne ? backend.state.systemOne : backend.state.api[modelData]
                readonly property var credential: backend.state.credentials[modelData]
                readonly property var connection: backend.state.connections[modelData] || ({status: "", message: ""})
                readonly property string savedAddress: api.baseUrl
                readonly property string savedModel: api.model || ""
                readonly property bool addressChanged: addressField.text.trim() !== savedAddress
                readonly property bool keySaved: !addressChanged && (credential.configured || credential.mask === "需要重新配置")
                readonly property bool checking: connection.status === "running"
                readonly property bool verified: connection.status === "verified"
                readonly property bool canConnect: !checking && !!addressField.text.trim()
                readonly property bool canApply: verified && canConnect
                    && (isSystemOne || (!!connection.model && modelField.text.trim() === connection.model))
                readonly property var availableModels: isSystemOne ? [] : discoveredModels
                    || (addressChanged || keyField.text.trim() ? [] : api.availableModels)
                readonly property string statusMessage: {
                    if (checking || verified || connection.status === "error") return connection.message
                    return draftEdited ? "请测试连接后再点击「应用」" : connection.message
                }
                property var decisionModels: page.judgePreferences.systemone_models
                property var discoveredModels: null
                property bool draftEdited: false
                property bool modelEdited: false
                property string shownCheck: ""

                function editDraft(connectionFieldsChanged) {
                    draftEdited = true
                    if (connectionFieldsChanged) discoveredModels = null
                    backend.discardApiChecks(modelData)
                }
                function connectApi() {
                    if (!canConnect) return
                    if (isSystemOne)
                        backend.connectApi(modelData, addressField.text, keyField.text, "", decisionModels)
                    else
                        backend.connectApi(modelData, addressField.text, keyField.text,
                                           addressChanged && !modelEdited ? "" : modelField.text)
                }
                function applyApi() {
                    if (!canApply) return
                    const saved = isSystemOne
                        ? backend.applyApi(modelData, addressField.text, keyField.text, "", decisionModels)
                        : backend.applyApi(modelData, addressField.text, keyField.text, modelField.text)
                    if (saved) resetDraft()
                }
                function resetDraft() {
                    addressField.text = Qt.binding(() => providerCard.savedAddress)
                    modelField.text = Qt.binding(() => providerCard.savedModel)
                    keyField.clear()
                    discoveredModels = null
                    draftEdited = false
                    modelEdited = false
                    decisionModels = Qt.binding(() => page.judgePreferences.systemone_models)
                }
                function toggleChoice(choices, selection, value) {
                    return choices.filter(option => option === value
                        ? selection.indexOf(option) === -1 : selection.indexOf(option) !== -1)
                }
                onConnectionChanged: {
                    if (!modelField || isSystemOne || connection.status !== "verified" || connection.checkId === shownCheck) return
                    shownCheck = connection.checkId
                    discoveredModels = connection.models
                    modelField.text = connection.model
                }
                Layout.fillWidth: true
                implicitHeight: apiSettings.implicitHeight + 40
                radius: 16; color: Theme.card

                ColumnLayout {
                    id: apiSettings
                    anchors.fill: parent; anchors.margins: 20; spacing: 10
                    RowLayout {
                        Layout.fillWidth: true; spacing: page.formColumnSpacing
                        Icon { name: providerCard.isSystemOne ? "bolt" : "key"; color: Theme.secondary; implicitWidth: 18; implicitHeight: 18 }
                        Text {
                            objectName: "apiTitle" + providerCard.modelData
                            text: providerCard.roleTitle
                            color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.cardTitleSize; font.weight: Theme.emphasisWeight
                            Layout.fillWidth: true; Layout.minimumWidth: 0; elide: Text.ElideRight
                        }
                        EvaluatorToggle {
                            objectName: providerCard.isSystemOne ? "systemOneToggle" : providerCard.isJudge ? "llmJudgeToggle" : ""
                            visible: providerCard.isJudge || providerCard.isSystemOne
                            value: (providerCard.isSystemOne ? page.judgePreferences.systemone_enabled
                                                             : page.judgePreferences.llm_enabled) ? "on" : "off"
                            onChosen: value => {
                                if (providerCard.isSystemOne) backend.setSystemOneEnabled(value === "on")
                                else backend.setLlmJudgeEnabled(value === "on")
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: page.formColumnSpacing
                        FormLabel { text: "Base URL" }
                        ArenaField {
                            id: addressField
                            objectName: "baseUrlField" + providerCard.modelData
                            Layout.fillWidth: true
                            text: providerCard.savedAddress
                            placeholderText: "输入 Base URL"
                            font.pixelSize: page.settingsTextSize
                            maximumLength: 2048
                            Accessible.name: providerCard.roleTitle + " 的 Base URL"
                            onTextEdited: providerCard.editDraft(true)
                            onAccepted: providerCard.connectApi()
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: page.formColumnSpacing
                        FormLabel { text: "API Key" }
                        ArenaField {
                            id: keyField
                            objectName: providerCard.isSystemOne ? "systemOneKeyField" : "keyField" + providerCard.modelData
                            Layout.fillWidth: true
                            font.pixelSize: page.settingsTextSize
                            font.letterSpacing: text.length > 0 ? -7 : 0
                            echoMode: TextInput.Password
                            passwordCharacter: "•"
                            placeholderText: providerCard.keySaved
                                ? (providerCard.credential.configured ? "已保存，可输入新 Key" : "请重新输入 API Key")
                                : providerCard.isSystemOne ? "输入 SystemOne API Key" : "如接口需要，请填写"
                            maximumLength: 512
                            Accessible.name: providerCard.roleTitle + " 的 API Key"
                            onTextEdited: providerCard.editDraft(true)
                            onAccepted: providerCard.connectApi()
                        }
                    }
                    RowLayout {
                        visible: !providerCard.isSystemOne
                        Layout.fillWidth: true; spacing: page.formColumnSpacing
                        FormLabel { text: "模型名称" }
                        ArenaField {
                            id: modelField
                            objectName: "modelField" + providerCard.modelData
                            Layout.fillWidth: true
                            text: providerCard.savedModel
                            placeholderText: "输入模型 ID"
                            font.pixelSize: page.settingsTextSize
                            maximumLength: 255
                            Accessible.name: providerCard.roleTitle + " 的模型名称"
                            onTextEdited: {
                                providerCard.modelEdited = true
                                providerCard.editDraft(false)
                            }
                        }
                        OptionPicker {
                            id: modelPicker
                            objectName: "modelPicker" + providerCard.modelData
                            visible: providerCard.availableModels.length > 0
                            implicitHeight: page.formRowHeight
                            options: providerCard.availableModels.map(model => ({label: model, value: model}))
                            value: modelField.text.trim()
                            displayText: "模型列表"
                            popup.width: Math.max(modelPicker.width, Math.min(360, modelField.width))
                            popup.x: modelPicker.width - modelPicker.popup.width
                            Accessible.name: providerCard.roleTitle + " 的模型列表"
                            onChosen: model => {
                                if (model === modelField.text.trim()) return
                                modelField.text = model
                                providerCard.modelEdited = true
                                providerCard.editDraft(false)
                            }
                        }
                    }
                    RowLayout {
                        visible: providerCard.isSystemOne
                        Layout.fillWidth: true; spacing: page.formColumnSpacing
                        FormLabel { text: "判别模型" }
                        Repeater {
                            model: providerCard.isSystemOne ? providerCard.api.allowedModels : []
                            SystemOneChoice {
                                required property string modelData
                                objectName: modelData === "Clef" ? "systemOneModelClef" : "systemOneModelD3"
                                text: modelData
                                selected: providerCard.decisionModels.indexOf(modelData) !== -1
                                onClicked: {
                                    providerCard.decisionModels = providerCard.toggleChoice(providerCard.api.allowedModels,
                                                                                             providerCard.decisionModels, modelData)
                                    providerCard.editDraft(false)
                                }
                                Accessible.name: "SystemOne 模型 " + modelData
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: page.formColumnSpacing
                        Text {
                            objectName: "apiStatus" + providerCard.modelData
                            text: providerCard.statusMessage
                            color: providerCard.connection.status === "error" ? Theme.error
                                : providerCard.verified || (providerCard.connection.status === "success" && text === providerCard.connection.message)
                                    ? Theme.success : Theme.secondary
                            font: formMetrics.font; wrapMode: Text.Wrap
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                        }
                        FormAction {
                            objectName: "clearApiButton" + providerCard.modelData
                            text: "清空"
                            onClicked: {
                                apiClearConfirmation.targetCard = providerCard
                                apiClearConfirmation.open()
                            }
                        }
                        FormAction {
                            objectName: providerCard.isSystemOne ? "connectSystemOneButton" : "connectApiButton" + providerCard.modelData
                            text: providerCard.checking ? "测试中…" : "测试"
                            enabled: providerCard.canConnect
                            onClicked: providerCard.connectApi()
                        }
                        FormAction {
                            objectName: providerCard.isSystemOne ? "applySystemOneKeyButton" : "applyModelButton" + providerCard.modelData
                            text: "应用"
                            enabled: providerCard.canApply
                            onClicked: providerCard.applyApi()
                        }
                    }
                    Text {
                        visible: providerCard.isSystemOne && page.judgePreferences.systemone_enabled && !providerCard.decisionModels.length
                        text: "请至少勾选 Clef 或 d3 中的一个 SystemOne 模型"
                        color: Theme.error
                        font.family: Theme.font; font.weight: Theme.bodyWeight; font.pixelSize: Theme.controlSize
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true; Layout.leftMargin: page.formControlInset
                    }
                }
            }
        }
        Rectangle {
            objectName: "localDataCard"
            Layout.fillWidth: true; implicitHeight: localDataContent.implicitHeight + 24; radius: 16; color: Theme.card
            ColumnLayout { id: localDataContent; anchors.fill: parent; anchors.margins: 20; anchors.topMargin: 12; anchors.bottomMargin: 12; spacing: 10
                Text { text: "本地数据"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.cardTitleSize; font.weight: Theme.emphasisWeight; Layout.fillWidth: true }
                ArenaField {
                    id: directoryField
                    objectName: "dataDirectoryField"
                    Layout.fillWidth: true; Layout.leftMargin: page.formControlInset
                    text: backend.state.dataDir
                    font.pixelSize: page.settingsTextSize
                    enabled: !backend.state.busy && !backend.state.connecting
                    selectByMouse: true; Accessible.name: "数据文件夹位置"
                    onAccepted: backend.setDataDirectory(text)
                }
                RowLayout {
                    Layout.fillWidth: true
                    Item { Layout.fillWidth: true }
                    ArenaButton { objectName: "selectDataDirectory"; text: "选择文件夹"; textSize: page.settingsTextSize; compact: true; Layout.preferredWidth: openDirectoryButton.implicitWidth; enabled: !backend.state.busy && !backend.state.connecting; onClicked: directoryPicker.open() }
                    ArenaButton { id: openDirectoryButton; objectName: "openDataDirectory"; text: "打开文件夹"; textSize: page.settingsTextSize; compact: true; onClicked: backend.openDataDirectory() }
                }
            }
        }
    }
}
