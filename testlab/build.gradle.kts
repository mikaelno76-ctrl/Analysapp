plugins {
    id("com.android.application")
}
android {
    namespace = "se.pulskarnan.testlab"
    compileSdk = 35
    defaultConfig {
        applicationId = "se.pulskarnan.testlab"
        minSdk = 29
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
