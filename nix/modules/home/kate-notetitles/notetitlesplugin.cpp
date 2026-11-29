// Names untitled notes. A few seconds after typing stops in an untitled document with enough
// text, it runs `spawnkit-notes name` in the background, which asks the configured agent for a
// title and reserves a file in the notes directory, then saves the document there so its tab
// carries the title. Kate never waits on the agent. Settings: ~/.config/spawnkit/notes.json.

#include <KPluginFactory>
#include <KTextEditor/Application>
#include <KTextEditor/Document>
#include <KTextEditor/Editor>
#include <KTextEditor/MainWindow>
#include <KTextEditor/Plugin>

#include <QDateTime>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPointer>
#include <QProcess>
#include <QStandardPaths>
#include <QTimer>
#include <QUrl>

namespace
{
const char *NamingProperty = "spawnkitNaming";
const char *FailedAtProperty = "spawnkitNamingFailedAt";
// After a failure (no network, agent signed out) wait before asking again.
constexpr qint64 RetryMs = 60 * 1000;
constexpr int NoteLimit = 8000;
}

class NoteTitlesPlugin final : public KTextEditor::Plugin
{
public:
    explicit NoteTitlesPlugin(QObject *parent, const QVariantList & = {})
        : KTextEditor::Plugin(parent)
    {
        QFile file(QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation) + QStringLiteral("/spawnkit/notes.json"));
        if (!file.open(QIODevice::ReadOnly)) {
            qWarning("notetitles: no %s, notes stay untitled", qPrintable(file.fileName()));
            return;
        }
        const QJsonObject settings = QJsonDocument::fromJson(file.readAll()).object();
        m_tool = settings.value(QStringLiteral("tool")).toString();
        m_idleMs = settings.value(QStringLiteral("idleSeconds")).toInt(4) * 1000;
        m_minCharacters = settings.value(QStringLiteral("minCharacters")).toInt(20);

        auto *app = KTextEditor::Editor::instance()->application();
        const auto documents = app->documents();
        for (KTextEditor::Document *doc : documents) {
            watch(doc);
        }
        connect(app, &KTextEditor::Application::documentCreated, this, &NoteTitlesPlugin::watch);
    }

    QObject *createView(KTextEditor::MainWindow *mainWindow) override
    {
        return new QObject(mainWindow);
    }

private:
    void watch(KTextEditor::Document *doc)
    {
        if (m_tool.isEmpty()) {
            return;
        }
        auto *timer = new QTimer(doc);
        timer->setSingleShot(true);
        timer->setInterval(m_idleMs);
        connect(doc, &KTextEditor::Document::textChanged, timer, qOverload<>(&QTimer::start));
        connect(timer, &QTimer::timeout, this, [this, doc] {
            name(doc);
        });
        // A restored untitled note gets its name without waiting for an edit.
        timer->start();
    }

    void name(KTextEditor::Document *doc)
    {
        if (!doc->url().isEmpty() || doc->property(NamingProperty).toBool()) {
            return;
        }
        const qint64 failedAt = doc->property(FailedAtProperty).toLongLong();
        if (failedAt && QDateTime::currentMSecsSinceEpoch() - failedAt < RetryMs) {
            return;
        }
        const QString text = doc->text();
        if (text.simplified().size() < m_minCharacters) {
            return;
        }
        doc->setProperty(NamingProperty, true);

        auto *process = new QProcess(doc);
        const QPointer<KTextEditor::Document> guard(doc);
        auto fail = [guard, process](const QString &why) {
            qWarning("notetitles: %s", qPrintable(why));
            process->deleteLater();
            if (guard) {
                guard->setProperty(NamingProperty, false);
                guard->setProperty(FailedAtProperty, QDateTime::currentMSecsSinceEpoch());
            }
        };
        connect(process, &QProcess::errorOccurred, this, [process, fail](QProcess::ProcessError error) {
            if (error == QProcess::FailedToStart) {
                fail(process->errorString());
            }
        });
        connect(process, &QProcess::finished, this, [guard, process, fail](int code, QProcess::ExitStatus status) {
            const QString path = QString::fromUtf8(process->readAllStandardOutput()).trimmed();
            if (status != QProcess::NormalExit || code != 0 || path.isEmpty()) {
                fail(QString::fromUtf8(process->readAllStandardError()).trimmed());
                return;
            }
            process->deleteLater();
            if (!guard) {
                QFile::remove(path);
                return;
            }
            guard->setProperty(NamingProperty, false);
            // Named meanwhile by a save, or emptied: drop the reserved file.
            if (!guard->url().isEmpty() || guard->isEmpty() || !guard->saveAs(QUrl::fromLocalFile(path))) {
                QFile::remove(path);
            }
        });
        process->start(m_tool, {QStringLiteral("name")});
        process->write(text.left(NoteLimit).toUtf8());
        process->closeWriteChannel();
    }

    QString m_tool;
    int m_idleMs = 4000;
    int m_minCharacters = 20;
};

K_PLUGIN_FACTORY_WITH_JSON(NoteTitlesPluginFactory, "notetitlesplugin.json", registerPlugin<NoteTitlesPlugin>();)

#include "notetitlesplugin.moc"
