import java.util.Properties

plugins {
    id("com.android.application")
}

// The release key. Updates install over the old app only when both are signed with the same key, so CI and this
// machine sign with one key: from the environment (CI, see .github/workflows/android.yml) or keystore.properties
// (local, gitignored). With neither, release builds fall back to the debug key.
val keyProps = Properties().apply {
    rootProject.file("keystore.properties").takeIf { it.exists() }?.inputStream()?.use(::load)
}
fun key(name: String, env: String): String? = System.getenv(env) ?: keyProps.getProperty(name)

// Each build gets a larger versionCode (minutes since 1970), so an update always counts as newer.
val code = (findProperty("versionCode") as String?)?.toInt() ?: (System.currentTimeMillis() / 60_000).toInt()
val name = (findProperty("versionName") as String?) ?: "dev"
// Where the app looks for updates: the latest GitHub release's assets (empty: no update checks).
val updateUrl = (findProperty("updateUrl") as String?)
    ?: "https://github.com/Ovation-SWE/bounty/releases/latest/download"

android {
    namespace = "app.bounty"
    compileSdk = 37

    defaultConfig {
        applicationId = "app.bounty"
        minSdk = 26
        targetSdk = 36
        versionCode = code
        versionName = name
        buildConfigField("String", "UPDATE_URL", "\"$updateUrl\"")
    }

    buildFeatures {
        buildConfig = true
    }

    signingConfigs {
        val store = key("storeFile", "BOUNTY_KEYSTORE")
        if (store != null) {
            create("release") {
                storeFile = file(store)
                storePassword = key("storePassword", "BOUNTY_KEYSTORE_PASSWORD")
                keyAlias = key("keyAlias", "BOUNTY_KEY_ALIAS")
                keyPassword = key("keyPassword", "BOUNTY_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.19.1")
    implementation("androidx.activity:activity-ktx:1.13.0")
    implementation("androidx.work:work-runtime:2.10.1")  // polls for notifications with the app closed
    implementation("com.google.android.gms:play-services-location:21.3.0")  // geofences for location reminders
    // Play Services brings Fragment 1.1; the speech sheet's registerForActivityResult needs 1.3 or later
    implementation("androidx.fragment:fragment:1.8.9")
}
