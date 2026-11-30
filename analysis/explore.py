import glob
import pandas as pd

files = sorted(glob.glob("data/historical/*.csv"))
print(f"{len(files)} monthly files: {files[0]} ... {files[-1]}")

df = pd.concat((pd.read_csv(f) for f in files), ignore_index=True)
print(f"Total rows: {len(df):,}")

print("\nLines (top 15):")
print(df["line"].value_counts().head(15))

print("\nTypes:")
print(df["type"].value_counts())

print("\nStatus:")
print(df["status"].value_counts())

print("\nDelay minutes (all rows):")
print(df["delay_minutes"].describe())
