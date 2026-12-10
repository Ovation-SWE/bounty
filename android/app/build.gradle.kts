plugins {
    id("com.android.application")
}

android {
    namespace = "app.bounty"
    compileSdk = 37

    defaultConfig {
        applicationId = "app.bounty"
        minSdk = 26
        targetSdk = 36
        versionCode = (System.currentTimeMillis() / 60_000).toInt()
        versionName = "0.1"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // A personal, sideloaded app: signed with the debug key so it installs as is.
            signingConfig = signingConfigs.getByName("debug")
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
}
