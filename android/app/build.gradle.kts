plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val releaseVersion = rootProject.file("VERSION").readText().trim()
val parts = releaseVersion.split('.').map { it.toInt() }
require(parts.size == 3 && parts.joinToString(".") == releaseVersion)
require(parts[0] in 0..2099 && parts.drop(1).all { it in 0..999 })

android {
    namespace = "ru.gaze.probe"
    compileSdk = 36

    defaultConfig {
        applicationId = "ru.gaze.android"
        minSdk = 31
        targetSdk = 36
        versionCode = parts[0] * 1_000_000 + parts[1] * 1000 + parts[2]
        versionName = releaseVersion
        resValue("string", "app_name", "Gaze")
    }
    buildTypes {
        debug {
            versionNameSuffix = "-probe"
            resValue("string", "app_name", "Gaze Probe")
        }
    }
    buildFeatures { compose = true; buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
kotlin { jvmToolchain(17) }

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.05.01"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.8.7")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("org.json:json:20240303")
    testImplementation("junit:junit:4.13.2")
}

androidComponents {
    onVariants(selector().withBuildType("debug")) { variant ->
        variant.applicationId.set("ru.gaze.probe")
    }
}
