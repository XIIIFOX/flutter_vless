allprojects {
    repositories {
        google()
        mavenCentral()
    }
}

val newBuildDir: Directory =
    rootProject.layout.buildDirectory
        .dir("../../build")
        .get()
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}
subprojects {
    project.evaluationDependsOn(":app")
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}

// Inspect the applied plugins in CI. The settings classpath also serves
// dependencies which still opt out of built-in Kotlin.
tasks.register("verifyBuiltInKotlin") {
    group = "verification"
    description = "Check that the Example and plugin use AGP's Kotlin compiler."
    val modules = listOf(project(":app"), project(":flutter_vless_android"))
    val legacy = modules.filter {
        it.plugins.hasPlugin("org.jetbrains.kotlin.android") || it.plugins.hasPlugin("kotlin-android")
    }.map { it.path }
    val missing = modules.filterNot { "compileReleaseKotlin" in it.tasks.names }.map { it.path }
    val enabled = providers.gradleProperty("android.builtInKotlin")
    doLast {
        check(enabled.getOrElse("true") == "true") { "Built-in Kotlin is disabled" }
        check(legacy.isEmpty()) { "Legacy Kotlin Android plugin applied to $legacy" }
        check(missing.isEmpty()) { "No Kotlin release compilation in $missing" }
    }
}
